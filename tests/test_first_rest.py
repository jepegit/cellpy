"""First rest trace: one curve per cell, earliest ``rest`` step only (#352)."""

import warnings

import pandas as pd
import pytest

from cellpy.collect import collect_first_rest, first_rest_collector, from_cells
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
