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


# ------------------------------------- state of charge and resistance per area


def _hppc(start="full", cycle=1, test_id=0, capacity_ah=1.0, resistance=0.05):
    """An HPPC test in 10 % steps, with the capacity counters of a tester (in Ah).

    From full: nine times a C/2 discharge of 10 %, a rest, and a 1C discharge
    pulse of 18 s (0.5 %); then the rest of the capacity. From empty: the same
    with charge. The voltage is 3.5 V plus ``resistance`` times the current.
    """
    sign, step_type = (-1, "discharge") if start == "full" else (1, "charge")

    def segment(step, kind, current, duration):
        return (cycle, step, kind, current, lambda t: 3.5 + resistance * current, duration)

    slow, fast = sign * 0.5 * capacity_ah, sign * capacity_ah
    segments = [segment(1, "rest", 0.0, 600)]
    for _ in range(9):
        segments += [
            segment(2, step_type, slow, 720),
            segment(3, "rest", 0.0, 600),
            segment(4, step_type, fast, 18),
            segment(5, "rest", 0.0, 60),
        ]
    segments += [segment(6, step_type, slow, 720 - 9 * 36), segment(7, "rest", 0.0, 600)]
    raw, steps = _frames(segments, dt=6.0, test_id=test_id)
    ah = (raw.current.abs() * raw.step_time.diff().clip(lower=0).fillna(0) / 3600).cumsum()
    zero = ah * 0
    raw["cumulative_charge_capacity"] = ah if sign > 0 else zero
    raw["cumulative_discharge_capacity"] = zero if sign > 0 else ah
    return raw, steps


# Each round takes 10 % in the slow step and 0.5 % in the pulse.
SOC_FROM_FULL = [100 - 10 * k - 0.5 * (k - 1) for k in range(1, 10)]


def test_the_table_is_unchanged_without_soc_and_area():
    table = pulse_resistance_frames(*_hppc())
    assert not [name for name in table.columns if name == "soc" or name.endswith("_areal")]


@pytest.mark.essential
@pytest.mark.parametrize("start", ["full", "empty"])
def test_soc_right_before_each_pulse(start):
    table = pulse_resistance_frames(*_hppc(start), soc=True)
    expected = SOC_FROM_FULL if start == "full" else [100 - soc for soc in SOC_FROM_FULL]
    assert table.soc.tolist() == pytest.approx(expected)


def test_soc_of_a_test_that_stops_half_way_needs_the_capacity():
    raw, steps = _hppc()
    steps = steps.iloc[: 1 + 4 * 5]  # five of the nine rounds
    raw = raw[raw.datapoint_num <= steps.datapoint_num_last.max()]
    # From the capacity alone: the fullest point is 100 %.
    table = pulse_resistance_frames(raw, steps, capacity=1.0)
    assert table.soc.tolist() == pytest.approx(SOC_FROM_FULL[:5])
    # A test that starts at 80 %.
    table = pulse_resistance_frames(raw, steps, capacity=1.0, soc_start=80)
    assert table.soc.tolist() == pytest.approx([soc - 20 for soc in SOC_FROM_FULL[:5]])


def test_soc_is_counted_over_the_selected_cycles():
    """A charge that does not fill the cell in cycle 1 does not move the SOC of cycle 2."""
    raw_1, steps_1 = _hppc("empty", cycle=1, capacity_ah=3.0)
    raw_2, steps_2 = _hppc("full", cycle=2)  # the counters start from 0 again
    shift = raw_1.datapoint_num.max() + 1
    raw_2["datapoint_num"] += shift
    steps_2[["datapoint_num_first", "datapoint_num_last"]] += shift
    raw = pd.concat([raw_1, raw_2], ignore_index=True)
    steps = pd.concat([steps_1, steps_2], ignore_index=True)

    table = pulse_resistance_frames(raw, steps, cycles=[2], soc=True)
    assert table.soc.tolist() == pytest.approx(SOC_FROM_FULL)
    # Over both cycles the 3 Ah charge is 100 %.
    table = pulse_resistance_frames(raw, steps, soc=True)
    assert table.soc.iloc[9] == pytest.approx(100 - 10 / 3)


def test_soc_is_counted_per_test():
    raw_a, steps_a = _hppc("full", test_id=0)
    raw_b, steps_b = _hppc("empty", test_id=1, capacity_ah=2.0)
    table = pulse_resistance_frames(
        pd.concat([raw_a, raw_b], ignore_index=True), pd.concat([steps_a, steps_b], ignore_index=True), soc=True
    )
    assert table.soc.tolist() == pytest.approx(SOC_FROM_FULL + [100 - soc for soc in SOC_FROM_FULL])


def test_soc_with_counters_in_milliampere_hours():
    raw, steps = _hppc()
    raw[["cumulative_charge_capacity", "cumulative_discharge_capacity"]] *= 1000
    table = pulse_resistance_frames(raw, steps, capacity=1.0, charge_to_ah=0.001)
    assert table.soc.tolist() == pytest.approx(SOC_FROM_FULL)


def test_soc_with_the_old_column_names():
    raw, steps = _hppc()
    raw = raw.rename(
        columns={
            "datapoint_num": "data_point",
            "cycle_num": "cycle_index",
            "potential": "voltage",
            "cumulative_charge_capacity": "charge_capacity",
            "cumulative_discharge_capacity": "discharge_capacity",
        }
    )
    table = pulse_resistance_frames(raw, steps, soc=True)
    assert table.soc.tolist() == pytest.approx(SOC_FROM_FULL)


def test_soc_says_what_is_wrong():
    raw, steps = _hppc()
    with pytest.raises(ValueError, match="cumulative_charge_capacity"):
        pulse_resistance_frames(raw.drop(columns="cumulative_charge_capacity"), steps, soc=True)
    with pytest.raises(ValueError, match="capacity must be"):
        pulse_resistance_frames(raw, steps, capacity=0)
    with pytest.raises(ValueError, match="area must be"):
        pulse_resistance_frames(raw, steps, area=0)


def test_soc_is_empty_when_no_capacity_was_counted():
    raw, steps = _hppc()
    raw[["cumulative_charge_capacity", "cumulative_discharge_capacity"]] = 0.0
    assert pulse_resistance_frames(raw, steps, soc=True).soc.isna().all()


@pytest.mark.essential
def test_resistance_per_area():
    raw, steps = _frames([REST, _pulse(17.9)])
    row = pulse_resistance_frames(raw, steps, area=2.5).iloc[0]
    assert row.r_first_areal == pytest.approx(2.5 * (3.340 - 3.300) / 1.72)
    assert row.r_10s_areal == pytest.approx(2.5 * row.r_10s)
    assert np.isnan(row.r_30s_areal)  # censored
    assert row.r_end_areal == pytest.approx(2.5 * row.r_end)


@pytest.fixture
def ndax_cell(parameters):
    import cellpy

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return cellpy.get(parameters.nw_nda_file_path, instrument="neware_nda")


def test_area_true_takes_the_area_of_the_cell(ndax_cell):
    ndax_cell.active_electrode_area = "150 mm**2"
    row = pulse_resistance(ndax_cell, area=True).iloc[0]
    assert row.r_first_areal == pytest.approx(1.5 * row.r_first)


def test_area_true_warns_when_the_cell_has_the_placeholder_area(ndax_cell):
    from cellpy.readers.opening import PlaceholderMetadataWarning

    with pytest.warns(PlaceholderMetadataWarning, match="area"):
        pulse_resistance(ndax_cell, area=True)


def test_soc_of_a_cell_uses_its_raw_units(ndax_cell):
    raw = ndax_cell.data.raw
    in_rest = raw.datapoint_num <= 3601
    # The file counts in mAh: let 150 mAh be charged before the pulse.
    raw["cumulative_charge_capacity"] += 150.0
    raw.loc[in_rest, "cumulative_charge_capacity"] = np.linspace(0, 150, in_rest.sum())
    row = pulse_resistance(ndax_cell, capacity=1.5, soc_start=20).iloc[0]
    assert row.soc == pytest.approx(30)


def test_soc_when_the_rest_belongs_to_the_cycle_before_the_selected_one():
    rest_before = (1, 1, "rest", 0.0, lambda t: 3.5, 600)
    pulse = (2, 2, "discharge", -1.0, lambda t: 3.4, 36)
    raw, steps = _frames([rest_before, pulse], dt=6.0)
    raw["cumulative_charge_capacity"] = 0.0
    raw["cumulative_discharge_capacity"] = np.where(raw.cycle_num == 2, raw.step_time / 3600, 0.0)
    table = pulse_resistance_frames(raw, steps, cycles=[2], capacity=1.0, soc_start=60)
    assert table.soc.tolist() == pytest.approx([60])
