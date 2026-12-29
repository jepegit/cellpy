"""Voltage and current versus time for the steps of one type in a cycle (#155)."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import cellpy
from cellpy.readers.cellreader import CellpyCell

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"

# (test_id, cycle, step, type, step times, test times)
STEPS = [
    (1, 1, 1, "charge", [0.0, 10.0], [100.0, 110.0]),
    (1, 1, 2, "cv_charge", [0.0, 5.0], [110.0, 115.0]),
    (1, 1, 3, "rest", [0.0, 60.0], [115.0, 175.0]),
    (1, 1, 4, "charge", [0.0, 20.0], [175.0, 195.0]),
    (1, 2, 1, "charge", [0.0, 10.0], [300.0, 310.0]),
    (1, 2, 5, "ocvrlx_down", [0.0, 10.0], [310.0, 320.0]),
]


def make_cell(steps=STEPS) -> CellpyCell:
    raw, table = [], []
    point = 0
    for test_id, cycle, step, step_type, step_times, test_times in steps:
        first = point + 1
        for step_time, test_time in zip(step_times, test_times):
            point += 1
            raw.append(
                {
                    "test_id": test_id,
                    "cycle_num": cycle,
                    "step_num": step,
                    "datapoint_num": point,
                    "step_time": step_time,
                    "test_time": test_time,
                    "potential": 3.0 + point / 100,
                    "current": point / 1000,
                }
            )
        table.append(
            {
                "test_id": test_id,
                "cycle_num": cycle,
                "step_num": step,
                "step_type": step_type,
                "datapoint_num_first": first,
                "datapoint_num_last": point,
            }
        )
    cell = CellpyCell(initialize=True)
    cell.data.raw = pd.DataFrame(raw)
    cell.data.steps = pd.DataFrame(table)
    return cell


def test_columns_and_values_of_one_step():
    data = make_cell().get_step_data(1, "cv_charge")

    assert data.to_dict("list") == {
        "test_id": [1, 1],
        "cycle_num": [1, 1],
        "step_num": [2, 2],
        "step_type": ["cv_charge", "cv_charge"],
        "time": [0.0, 5.0],
        "step_time": [0.0, 5.0],
        "test_time": [110.0, 115.0],
        "potential": [3.03, 3.04],
        "current": [0.003, 0.004],
    }


def test_all_steps_of_the_type_are_returned_with_the_time_between_them():
    data = make_cell().get_step_data(1, "charge")

    assert data["step_num"].tolist() == [1, 1, 4, 4]
    assert data["time"].tolist() == [0.0, 10.0, 75.0, 95.0]


@pytest.mark.parametrize("pick, step", [(0, 1), (1, 4), (-1, 4)])
def test_pick_selects_one_of_the_steps(pick, step):
    data = make_cell().get_step_data(1, "charge", pick=pick)

    assert data["step_num"].tolist() == [step, step]
    assert data["time"].iloc[0] == 0.0


def test_pick_outside_the_range_gives_an_empty_frame_with_columns():
    cell = make_cell()
    data = cell.get_step_data(1, "charge", pick=2)

    assert data.empty
    assert list(data.columns) == list(cell.get_step_data(1, "charge").columns)


@pytest.mark.parametrize("time_start, expected", [(0.0, [0.0, 5.0]), (7.5, [7.5, 12.5]), (None, [110.0, 115.0])])
def test_time_starts_where_asked_for(time_start, expected):
    assert make_cell().get_step_data(1, "cv_charge", time_start=time_start)["time"].tolist() == expected


@pytest.mark.parametrize(
    "step, expected",
    [
        (["charge", "cv_charge"], [1, 2, 4]),
        (3, [3]),
        ([3, 2], [2, 3]),
        (["rest", 1], [1, 3]),
    ],
)
def test_step_can_be_types_numbers_or_a_list(step, expected):
    assert make_cell().get_step_data(1, step)["step_num"].unique().tolist() == expected


def test_ocv_means_both_relaxation_types():
    assert make_cell().get_step_data(2, "ocv")["step_type"].unique().tolist() == ["ocvrlx_down"]


@pytest.mark.parametrize("cycle", [[1, 2], None])
def test_several_cycles_start_at_the_same_time_and_pick_their_own_step(cycle):
    data = make_cell().get_step_data(cycle, "charge", pick=0)

    assert data["cycle_num"].tolist() == [1, 1, 2, 2]
    assert data["time"].tolist() == [0.0, 10.0, 0.0, 10.0]


def test_unknown_step_type_is_an_error():
    with pytest.raises(ValueError, match="chrage"):
        make_cell().get_step_data(1, "chrage")


def test_missing_step_table_is_an_error():
    cell = make_cell()
    cell.data.steps = cell.data.steps.head(0)
    with pytest.raises(ValueError, match="make_step_table"):
        cell.get_step_data(1, "charge")


def test_rows_of_a_later_step_with_the_same_number_stay_out():
    """With usteps the step table has one row for each time a step number is run."""
    cell = make_cell([(1, 1, 1, "charge", [0.0, 1.0], [0.0, 1.0]), (1, 1, 1, "rest", [0.0, 1.0], [2.0, 3.0])])

    assert cell.get_step_data(1, "charge")["test_time"].tolist() == [0.0, 1.0]


def test_two_tests_with_the_same_cycle_number_are_kept_apart():
    cell = make_cell([(1, 1, 1, "charge", [0.0, 1.0], [0.0, 1.0]), (2, 1, 1, "charge", [0.0, 1.0], [50.0, 51.0])])
    data = cell.get_step_data(1, "charge", pick=0)

    assert data["test_id"].tolist() == [1, 1, 2, 2]
    assert data["time"].tolist() == [0.0, 1.0, 0.0, 1.0]


def test_different_test_id_in_steps_and_raw_of_one_test():
    """Old HDF5 files can have 0 in the steps and the tester's own id in the raw rows."""
    cell = make_cell()
    cell.data.steps["test_id"] = 0

    assert len(cell.get_step_data(1, "cv_charge")) == 2


def test_the_raw_data_is_not_changed():
    cell = make_cell()
    before = cell.data.raw.copy()
    cell.get_step_data(1, "charge")

    pd.testing.assert_frame_equal(cell.data.raw, before)


def test_real_file_gives_the_same_as_the_sget_methods():
    cell = cellpy.get(PEC_FILE, instrument="pec_csv", mass=2.0, testing=True)
    step = cell.get_step_numbers("charge", cycle_number=2)[2][0]

    data = cell.get_step_data(2, "charge", pick=0)

    assert len(data) > 0
    assert data["potential"].tolist() == cell.sget_voltage(2, step).tolist()
    assert data["current"].tolist() == cell.sget_current(2, step).tolist()
    assert data["test_time"].tolist() == cell.sget_timestamp(2, step).tolist()


@pytest.mark.filterwarnings("ignore:.*native_schema=False")
def test_cell_with_the_old_column_names():
    """The old runtime names the columns differently, also those that the schema does not know."""
    cell = CellpyCell(initialize=True, native_schema=False)
    native = make_cell()
    raw, steps = cell.schema.raw, cell.schema.steps
    raw_names = ["cycle_num", "step_num", "datapoint_num", "step_time", "test_time", "potential", "current"]
    cell.data.raw = native.data.raw[raw_names].rename(columns={name: getattr(raw, name) for name in raw_names})
    old_names = {name: getattr(steps, name) for name in ("cycle_num", "step_num", "step_type")}
    old_names |= {"datapoint_num_first": "point_first", "datapoint_num_last": "point_last"}
    cell.data.steps = native.data.steps[list(old_names)].rename(columns=old_names)

    data = cell.get_step_data(1, "charge", pick=-1)

    assert data[raw.potential].tolist() == native.get_step_data(1, "charge", pick=-1)["potential"].tolist()
    assert data["time"].tolist() == [0.0, 20.0]
