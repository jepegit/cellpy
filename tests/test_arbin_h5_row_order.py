"""Arbin .h5 exports where a block of rows is out of order."""

import warnings

import pandas as pd
import pytest

import cellpy
from cellpy.readers.instruments.arbin_sql_h5 import join_resumed_segments
from cellpy.readers.instruments.harmonize import ResetGranularityWarning

CHARGE = 0.0032  # Ah
DISCHARGE = 0.0034
CURRENT = 1e-3
ROWS_PER_STEP = 20


def _data(test_id=1, first_cycle=1, start=0.0):
    """One Test_ID in the right order: two cycles of charge, rest, discharge, rest."""
    rows, time = [], start
    for cycle in (first_cycle, first_cycle + 1):
        charge = discharge = 0.0
        for step, sign in enumerate((1, 0, -1, 0), start=1):
            amount = {0: 0.0, 1: CHARGE, -1: DISCHARGE}[sign]
            duration = amount / CURRENT * 3600 or 600.0
            for i in range(ROWS_PER_STEP):
                part = i / (ROWS_PER_STEP - 1)
                q_c = charge + part * amount * (sign > 0)
                q_d = discharge + part * amount * (sign < 0)
                rows.append(
                    {
                        "Test_ID": test_id,
                        "Data_Point": len(rows) + 1,
                        "Date_Time": int((1.77e9 + time + part * duration) * 1e7),
                        "Test_Time": time + part * duration,
                        "Step_Time": part * duration,
                        "Cycle_Index": cycle,
                        "Step_Index": step,
                        "Current": sign * CURRENT,
                        "Voltage": {0: 3.3, 1: 3.0 + 1.2 * part, -1: 4.2 - 1.2 * part}[sign],
                        "Power": 0.0,
                        "Charge_Capacity": q_c,
                        "Discharge_Capacity": q_d,
                        "Charge_Energy": 3.5 * q_c,
                        "Discharge_Energy": 3.3 * q_d,
                        "Internal_Resistance": 0.0,
                        "Aux_Voltage_1": 0.0,
                    }
                )
            charge, discharge, time = q_c, q_d, time + duration + 1
    return pd.DataFrame(rows)


def _move_to_end(data, first, last):
    """The rows at positions first..last-1 come after all the others."""
    return pd.concat([data.iloc[:first], data.iloc[last:], data.iloc[first:last]])


def _load(path, data):
    """The cell and its counter warnings."""
    with pd.HDFStore(path, mode="w") as store:
        store.put("data_df", data)
        store.put("info_df", pd.DataFrame({"Test_ID": [1], "IV_Ch_ID": [2], "SpecificMASS": [1.0]}))
        store.put("stat_df", pd.DataFrame({"Test_ID": [1]}))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cell = cellpy.get(path, instrument="arbin_sql_h5", mass=1.0)
    return cell, [str(w.message) for w in caught if issubclass(w.category, ResetGranularityWarning)]


def _two_tests():
    """One test that was resumed: Test_ID 2 starts at data point 1 again."""
    first = _data(test_id=1)
    second = _data(test_id=2, first_cycle=3, start=first["Test_Time"].iloc[-1] + 60)
    return pd.concat([first, second], ignore_index=True)


@pytest.mark.essential
@pytest.mark.parametrize(
    "data, moved",
    [
        (_data(), (5, 30)),
        (_data(), (0, 100)),
        (_two_tests(), (5, 30)),
        (_two_tests(), (100, 200)),
        (_two_tests(), (0, 160)),
    ],
    ids=["one_test", "one_test_start_last", "two_tests", "block_over_both_tests", "tests_swapped"],
)
def test_a_moved_block_gives_the_same_cell(tmp_path, data, moved):
    expected, _ = _load(tmp_path / "ordered.h5", data)
    cell, messages = _load(tmp_path / "moved.h5", _move_to_end(data, *moved))
    assert messages == []
    pd.testing.assert_frame_equal(cell.data.raw, expected.data.raw)
    pd.testing.assert_frame_equal(cell.data.summary, expected.data.summary)
    assert cell.data.summary["charge_capacity"].tolist() == pytest.approx([CHARGE] * len(cell.data.summary))
    assert cell.data.meta_common.start_datetime == expected.data.meta_common.start_datetime


@pytest.mark.essential
def test_repeated_data_points_are_ordered_by_time():
    """Two runs under one Test_ID, both from data point 1, must not be mixed."""
    first = _data()
    second = _data(first_cycle=3, start=first["Test_Time"].iloc[-1] + 60)
    in_order = pd.concat([first, second], ignore_index=True)
    joined = join_resumed_segments(_move_to_end(in_order, 10, 50))
    pd.testing.assert_frame_equal(joined, in_order)


def test_a_restart_at_the_same_time_is_left_alone():
    """The second run starts at the time of the last row of the first run."""
    first = _data()
    second = _data(first_cycle=3, start=first["Test_Time"].iloc[-1])
    in_order = pd.concat([first, second], ignore_index=True)
    pd.testing.assert_frame_equal(join_resumed_segments(in_order), in_order)


def test_rows_in_order_are_left_alone():
    data = _data()
    pd.testing.assert_frame_equal(join_resumed_segments(data), data)
