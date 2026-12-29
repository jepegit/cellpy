"""Voltage traces of one step type: first rest by default, any type, all steps (#352)."""

import warnings

import pandas as pd
import pytest

import cellpy
from cellpy.collect import collect_first_rest, first_rest_collector, from_cells, step_type_collector
from cellpy.readers.cellreader import CellpyCell


def _cell(steps, raw) -> CellpyCell:
    cell = CellpyCell(initialize=True)
    cell.data.steps = pd.DataFrame(steps)
    cell.data.raw = pd.DataFrame(raw)
    return cell


def _wetting_cell():
    """Charge, then the first rest, then a later rest. An ocvrlx sits first."""
    steps = {
        "cycle_num": [1, 1, 1, 1],
        "step_num": [1, 2, 3, 4],
        "step_type": ["ocvrlx_up", "charge", "rest", "rest"],
        "datapoint_num_first": [1, 4, 7, 10],
        "test_id": [1, 1, 1, 1],
    }
    raw = {
        "cycle_num": [1, 1, 1, 1, 1, 1],
        "step_num": [1, 2, 3, 3, 4, 4],
        "step_type": ["ocvrlx_up", "charge", "rest", "rest", "rest", "rest"],
        "step_time": [0.0, 0.0, 0.0, 1.0, 0.0, 5.0],
        "test_time": [0.0, 3.0, 10.0, 11.0, 20.0, 25.0],
        "potential": [3.4, 3.5, 3.2, 3.25, 3.0, 2.9],
        "datapoint_num": [1, 4, 7, 8, 10, 11],
        "test_id": [1, 1, 1, 1, 1, 1],
    }
    return _cell(steps, raw)


@pytest.mark.essential
def test_get_first_rest_skips_ocvrlx_and_later_rests():
    trace = _wetting_cell().get_first_rest()
    assert trace["step_num"].unique().tolist() == [3]
    assert trace["potential"].tolist() == [3.2, 3.25]
    assert trace["step_time"].tolist() == [0.0, 1.0]
    assert list(trace.columns)[:5] == [
        "cycle_num",
        "step_num",
        "step_time",
        "test_time",
        "potential",
    ]


@pytest.mark.essential
def test_same_step_number_in_another_cycle_stays_out():
    """Cycle 2 reuses step 1. Only the rest's own cycle is returned."""
    steps = {
        "cycle_num": [1, 2],
        "step_num": [1, 1],
        "step_type": ["charge", "rest"],
        "datapoint_num_first": [1, 5],
        "test_id": [1, 1],
    }
    raw = {
        "cycle_num": [1, 1, 2, 2],
        "step_num": [1, 1, 1, 1],
        "step_time": [0.0, 1.0, 0.0, 2.0],
        "test_time": [0.0, 1.0, 10.0, 12.0],
        "potential": [4.0, 4.1, 3.1, 3.15],
        "datapoint_num": [1, 2, 5, 6],
        "test_id": [1, 1, 1, 1],
    }
    trace = _cell(steps, raw).get_first_rest()
    assert trace["cycle_num"].unique().tolist() == [2]
    assert trace["potential"].tolist() == [3.1, 3.15]


def test_earliest_rest_wins_across_tests():
    """One curve per cell: the rest with the smaller datapoint, not per test."""
    steps = {
        "cycle_num": [1, 1],
        "step_num": [1, 1],
        "step_type": ["rest", "rest"],
        "datapoint_num_first": [50, 1],
        "test_id": [1, 2],
    }
    raw = {
        "cycle_num": [1, 1],
        "step_num": [1, 1],
        "step_time": [0.0, 0.0],
        "test_time": [9.0, 0.0],
        "potential": [2.5, 3.6],
        "datapoint_num": [50, 1],
        "test_id": [1, 2],
    }
    trace = _cell(steps, raw).get_first_rest()
    assert trace["test_id"].tolist() == [2]
    assert trace["potential"].tolist() == [3.6]


def test_no_rest_is_an_empty_frame():
    steps = {
        "cycle_num": [1],
        "step_num": [1],
        "step_type": ["charge"],
        "datapoint_num_first": [1],
        "test_id": [1],
    }
    raw = {
        "cycle_num": [1],
        "step_num": [1],
        "step_time": [0.0],
        "test_time": [0.0],
        "potential": [3.0],
        "datapoint_num": [1],
        "test_id": [1],
    }
    trace = _cell(steps, raw).get_first_rest()
    assert trace.empty
    assert "potential" in trace.columns


@pytest.mark.essential
def test_collect_one_curve_per_cell_and_names_a_skip():
    good = _wetting_cell()
    empty = _cell(
        {
            "cycle_num": [1],
            "step_num": [1],
            "step_type": ["ir"],
            "datapoint_num_first": [1],
            "test_id": [1],
        },
        {
            "cycle_num": [1],
            "step_num": [1],
            "step_time": [0.0],
            "test_time": [0.0],
            "potential": [3.0],
            "datapoint_num": [1],
            "test_id": [1],
        },
    )
    batch = from_cells({"wet": good, "pulse": empty}, name="rests")
    with pytest.warns(UserWarning, match="pulse"):
        collected = collect_first_rest(batch)
    assert collected.kind == "first_rest"
    assert collected.meta.cells_included == ["wet"]
    assert collected.meta.cells_skipped == ["pulse"]
    assert collected.meta.options["x"] == "step_time"
    assert collected.data["cell"].unique().to_list() == ["wet"]
    assert collected.data["potential"].to_list() == [3.2, 3.25]


def test_collector_stores_x_and_a_full_batch_does_not_warn():
    batch = from_cells({"wet": _wetting_cell()})
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        holder = first_rest_collector(batch, x="test_time")
    assert holder.collection.meta.options["x"] == "test_time"
    assert "step_time" in holder.data.columns
    assert "test_time" in holder.data.columns


def test_plot_uses_the_requested_x_column():
    pytest.importorskip("plotly")
    batch = from_cells({"a": _wetting_cell(), "b": _wetting_cell()})
    fig = first_rest_collector(batch).plot(x="test_time")
    assert fig.layout.xaxis.title.text == "Test time"
    assert len(fig.data) == 2


def test_plot_matplotlib_uses_the_extra():
    pytest.importorskip("matplotlib")
    matplotlib = pytest.importorskip("matplotlib.pyplot")
    batch = from_cells({"a": _wetting_cell()})
    fig = collect_first_rest(batch).plot(backend="matplotlib")
    assert fig.axes[0].get_xlabel() == "Step time"
    assert fig.axes[0].get_ylabel() == "Potential"
    matplotlib.close(fig)


def test_plot_rejects_an_unknown_x_column():
    batch = from_cells({"a": _wetting_cell()})
    collected = collect_first_rest(batch)
    with pytest.raises(ValueError, match="not a column|has no column"):
        collected.plot(x="nope")


@pytest.mark.essential
def test_ustep_sharing_the_step_number_stays_outside_the_point_window():
    """A later segment can reuse cycle and step. Only the rest's points return."""
    steps = {
        "cycle_num": [1, 1],
        "step_num": [1, 1],
        "step_type": ["rest", "charge"],
        "datapoint_num_first": [1, 3],
        "datapoint_num_last": [2, 4],
        "test_id": [1, 1],
    }
    raw = {
        "cycle_num": [1, 1, 1, 1],
        "step_num": [1, 1, 1, 1],
        "step_time": [0.0, 1.0, 0.0, 1.0],
        "test_time": [0.0, 1.0, 2.0, 3.0],
        "potential": [3.2, 3.25, 3.8, 3.9],
        "datapoint_num": [1, 2, 3, 4],
        "test_id": [1, 1, 1, 1],
    }
    trace = _cell(steps, raw).get_first_rest()
    assert trace["potential"].tolist() == [3.2, 3.25]
    assert trace["datapoint_num"].tolist() == [1, 2]


@pytest.mark.essential
def test_legacy_point_first_orders_and_splits_tests():
    """Legacy headers: ``point_first`` / ``type`` / ``data_point``, raw ``test_id``."""
    cell = CellpyCell(initialize=True, native_schema=False)
    cell.data.steps = pd.DataFrame(
        {
            "cycle": [1, 1],
            "step": [1, 1],
            "type": ["rest", "rest"],
            "point_first": [50, 1],
            "point_last": [51, 2],
            "test_id": [1, 2],
        }
    )
    cell.data.raw = pd.DataFrame(
        {
            "cycle_index": [1, 1, 1, 1],
            "step_index": [1, 1, 1, 1],
            "step_time": [0.0, 1.0, 0.0, 1.0],
            "test_time": [9.0, 10.0, 0.0, 1.0],
            "voltage": [2.5, 2.4, 3.6, 3.61],
            "data_point": [1, 2, 1, 2],
            "test_id": [1, 1, 2, 2],
        }
    )
    trace = cell.get_first_rest()
    assert trace["potential"].tolist() == [3.6, 3.61]
    assert trace["test_id"].tolist() == [2, 2]


@pytest.mark.essential
def test_importing_the_plot_module_does_not_import_matplotlib():
    """The plotly path must not load pyplot via ``cellpy.plotting``."""
    import subprocess
    import sys

    script = (
        "import cellpy.collect.rest_plot, sys\n"
        "assert 'matplotlib' not in sys.modules\n"
        "assert 'matplotlib.pyplot' not in sys.modules\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def test_empty_collection_plot_raises():
    batch = from_cells(
        {
            "pulse": _cell(
                {
                    "cycle_num": [1],
                    "step_num": [1],
                    "step_type": ["ir"],
                    "datapoint_num_first": [1],
                },
                {
                    "cycle_num": [1],
                    "step_num": [1],
                    "step_time": [0.0],
                    "test_time": [0.0],
                    "potential": [1.0],
                    "datapoint_num": [1],
                },
            )
        }
    )
    with pytest.warns(UserWarning, match="pulse"):
        collected = collect_first_rest(batch)
    with pytest.raises(ValueError, match="empty"):
        collected.plot()


# --- other step types, and every step of a type -----------------------------


@pytest.mark.essential
def test_first_step_of_a_named_type():
    trace = _wetting_cell().get_first_rest(step_type="charge")
    assert trace["step_num"].tolist() == [2]
    assert trace["step_type"].tolist() == ["charge"]


@pytest.mark.essential
def test_first_of_several_types_is_the_earliest_of_them():
    """A drifting hold is ``ocvrlx_*``, a flat one is ``rest``: take what comes first."""
    cell = _wetting_cell()
    assert cell.get_first_rest(step_type=("rest", "ocv"))["step_num"].tolist() == [1]
    assert cell.get_first_rest(step_type="ocv")["step_type"].tolist() == ["ocvrlx_up"]


@pytest.mark.essential
def test_all_steps_are_numbered_in_time_order():
    trace = _wetting_cell().get_first_rest(all_steps=True)
    assert trace["step_num"].tolist() == [3, 3, 4, 4]
    assert trace["step_order"].tolist() == [1, 1, 2, 2]
    assert trace["potential"].tolist() == [3.2, 3.25, 3.0, 2.9]


@pytest.mark.essential
def test_all_steps_separates_usteps_with_the_same_step_number():
    steps = {
        "cycle_num": [1, 1, 1],
        "step_num": [1, 1, 1],
        "step_type": ["rest", "charge", "rest"],
        "datapoint_num_first": [1, 3, 5],
        "datapoint_num_last": [2, 4, 6],
        "test_id": [1, 1, 1],
    }
    raw = {
        "cycle_num": [1] * 6,
        "step_num": [1] * 6,
        "step_time": [0.0, 1.0] * 3,
        "test_time": [0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
        "potential": [3.2, 3.25, 3.8, 3.9, 3.7, 3.6],
        "datapoint_num": [1, 2, 3, 4, 5, 6],
        "test_id": [1] * 6,
    }
    trace = _cell(steps, raw).get_first_rest(all_steps=True)
    assert trace["datapoint_num"].tolist() == [1, 2, 5, 6]
    assert trace["step_order"].tolist() == [1, 1, 2, 2]


@pytest.mark.parametrize("step_type", ["ocvrlx", ("rest", "wetting"), ()])
def test_unknown_or_missing_step_type_raises(step_type):
    with pytest.raises(ValueError, match="step_type|step type"):
        _wetting_cell().get_first_rest(step_type=step_type)


@pytest.mark.essential
def test_collect_all_steps_of_a_type(tmp_path):
    batch = from_cells({"a": _wetting_cell(), "b": _wetting_cell()}, name="demo")
    collected = step_type_collector(batch, step_type="rest", all_steps=True).collection
    assert collected.meta.options["step_type"] == ["rest"]
    assert collected.meta.options["all_steps"] is True
    assert collected.data.group_by("cell").n_unique().sort("cell")["step_order"].to_list() == [2, 2]
    assert collected.name == "demo_all_rest"
    assert collect_first_rest(batch).name == "demo_first_rest"


def test_a_skipped_cell_warning_names_the_type_and_hints_at_ocvrlx():
    steps = {
        "cycle_num": [1],
        "step_num": [1],
        "step_type": ["ocvrlx_down"],
        "datapoint_num_first": [1],
    }
    raw = {
        "cycle_num": [1, 1],
        "step_num": [1, 1],
        "step_time": [0.0, 1.0],
        "test_time": [0.0, 1.0],
        "potential": [3.0, 2.9],
        "datapoint_num": [1, 2],
    }
    batch = from_cells({"drifting": _cell(steps, raw)})
    with pytest.warns(UserWarning, match=r"no rest step.*drifting.*'rest', 'ocv'"):
        collect_first_rest(batch)
    with pytest.warns(UserWarning, match="no charge step"):
        collect_first_rest(batch, step_type="charge")
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        assert collect_first_rest(batch, step_type=("rest", "ocv")).data.height == 2


def _y_values(line):
    return [None if pd.isna(value) else value for value in line.y]


def test_plotly_line_has_a_gap_between_steps():
    pytest.importorskip("plotly")
    batch = from_cells({"a": _wetting_cell(), "b": _wetting_cell()})
    fig = first_rest_collector(batch, all_steps=True).plot()
    assert [line.name for line in fig.data] == ["a", "b"]
    for line in fig.data:
        assert _y_values(line) == [3.2, 3.25, None, 3.0, 2.9]


def test_one_step_per_cell_is_drawn_without_extra_points():
    pytest.importorskip("plotly")
    batch = from_cells({"a": _wetting_cell(), "b": _wetting_cell()})
    for line in first_rest_collector(batch).plot().data:
        assert _y_values(line) == [3.2, 3.25]


def test_color_by_another_column():
    pytest.importorskip("plotly")
    batch = from_cells({"a": _wetting_cell(), "b": _wetting_cell()})
    collected = collect_first_rest(batch, all_steps=True)
    fig = collected.plot(color="step_num")
    assert [line.name for line in fig.data] == ["3", "4"]
    # Two cells share each line, so there is a gap between the cells as well.
    assert _y_values(fig.data[1])[1:] == [3.0, 2.9, None, 3.0, 2.9]
    with pytest.raises(ValueError, match="has no column"):
        collected.plot(color="nope")


def test_matplotlib_line_has_a_gap_between_steps():
    plt = pytest.importorskip("matplotlib.pyplot")
    batch = from_cells({"a": _wetting_cell()})
    fig = collect_first_rest(batch, all_steps=True).plot(backend="matplotlib")
    (line,) = fig.axes[0].lines
    assert pd.isna(line.get_ydata()).tolist() == [False, False, True, False, False]
    plt.close(fig)


@pytest.mark.essential
def test_one_test_with_another_id_in_the_raw_rows_is_found():
    """Old HDF5 files: ``test_id`` is 0 in the steps and the tester's id in raw."""
    cell = _wetting_cell()
    cell.data.steps["test_id"] = 0
    cell.data.raw["test_id"] = 1370
    assert cell.get_first_rest()["potential"].tolist() == [3.2, 3.25]


def test_first_rest_of_an_old_hdf5_file(parameters):
    cell = cellpy.get(parameters.gitt_file_path)
    trace = cell.get_first_rest()
    assert len(trace) == 4314
    assert cell.get_first_rest(all_steps=True)["step_order"].max() == 20


@pytest.mark.parametrize("step_time", [[0.0, 1.0, 0.0, 0.0, 1.0], [0.0, 1.0, 2.0, 3.0, 4.0]])
def test_gap_when_a_loop_visits_the_same_step_again(step_time):
    """Also when the step time does not start again, as in a Biologic file."""
    pytest.importorskip("plotly")
    steps = {
        "cycle_num": [1],
        "step_num": [4],
        "step_type": ["rest"],
        "datapoint_num_first": [1],
        "datapoint_num_last": [5],
    }
    raw = {
        "cycle_num": [1, 1, 1, 1, 1],
        "step_num": [4, 4, 5, 4, 4],
        "step_time": step_time,
        "test_time": [0.0, 1.0, 2.0, 3.0, 4.0],
        "potential": [3.0, 3.1, 3.9, 3.2, 3.3],
        "datapoint_num": [1, 2, 3, 4, 5],
    }
    collected = collect_first_rest(from_cells({"loop": _cell(steps, raw)}))
    assert collected.data["visit"].to_list() == [1, 1, 2, 2]
    (line,) = collected.plot().data
    assert _y_values(line) == [3.0, 3.1, None, 3.2, 3.3]


def test_visits_stay_in_order_without_datapoint_numbers():
    steps = {"cycle_num": [1], "step_num": [4], "step_type": ["rest"]}
    raw = {
        "cycle_num": [1, 1, 1, 1, 1],
        "step_num": [4, 4, 5, 4, 4],
        "step_time": [0.0, 1.0, 0.0, 0.0, 1.0],
        "test_time": [0.0, 1.0, 2.0, 3.0, 4.0],
        "potential": [3.0, 3.1, 3.9, 3.2, 3.3],
    }
    trace = _cell(steps, raw).get_first_rest()
    assert trace["potential"].tolist() == [3.0, 3.1, 3.2, 3.3]
    assert trace["visit"].tolist() == [1, 1, 2, 2]


def test_two_step_rows_can_share_raw_rows():
    """No data point numbers and no test time: nothing tells the two steps apart."""
    steps = {"cycle_num": [1, 1], "step_num": [4, 4], "step_type": ["rest", "rest"]}
    raw = {"cycle_num": [1, 1], "step_num": [4, 4], "step_time": [0.0, 1.0], "potential": [3.0, 3.1]}
    trace = _cell(steps, raw).get_first_rest(all_steps=True)
    assert trace["step_order"].tolist() == [1, 1, 2, 2]


@pytest.mark.essential
def test_step_type_collector_and_the_first_rest_name():
    batch = from_cells({"a": _wetting_cell()})
    assert step_type_collector(batch, step_type="charge").data["step_num"].to_list() == [2]
    assert first_rest_collector(batch).data.equals(step_type_collector(batch, step_type="rest").data)
