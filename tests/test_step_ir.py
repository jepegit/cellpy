"""Opt-in step-jump internal resistance (#313)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from cellpy.readers.cellreader import CellpyCell
from cellpy.utils import step_ir as ir


def _step(**kwargs):
    base = {
        "test_id": 0,
        "cycle_num": 1,
        "step_num": 1,
        "step_type": "rest",
        "datapoint_num_first": 0,
        "potential_first": 0.0,
        "potential_last": 0.0,
        "current_first": 0.0,
        "current_last": 0.0,
    }
    base.update(kwargs)
    return base


def _steps(*rows):
    return pd.DataFrame(rows)


def _summary(cycles, test_id=None):
    data = {"cycle_num": list(cycles), "charge_capacity": [1.0] * len(cycles)}
    if test_id is not None:
        data["test_id"] = list(test_id)
    return pd.DataFrame(data)


def test_ohm_across_rest_charge_rest_discharge():
    """Signed ΔV/ΔI is positive at both ends of charge and discharge."""
    steps = _steps(
        _step(step_num=1, step_type="rest", datapoint_num_first=1, potential_first=3.0, potential_last=3.0),
        _step(
            step_num=2,
            step_type="charge",
            datapoint_num_first=2,
            potential_first=3.1,
            potential_last=4.0,
            current_first=1.0,
            current_last=1.0,
        ),
        _step(step_num=3, step_type="ocvrlx_down", datapoint_num_first=3, potential_first=3.9, potential_last=3.85),
        _step(
            step_num=4,
            step_type="discharge",
            datapoint_num_first=4,
            potential_first=3.7,
            potential_last=2.5,
            current_first=-1.0,
            current_last=-1.0,
        ),
        _step(step_num=5, step_type="ocvrlx_up", datapoint_num_first=5, potential_first=2.6, potential_last=2.7),
    )
    out, summary = ir.add_step_ir_frames(steps, _summary([1]))
    charge = out[out["step_type"] == "charge"].iloc[0]
    discharge = out[out["step_type"] == "discharge"].iloc[0]
    assert charge[ir.STEP_IR_START] == pytest.approx(0.1)
    assert charge[ir.STEP_IR_END] == pytest.approx(0.1)
    assert charge[ir.STEP_RELAXATION] == pytest.approx(3.9)
    assert charge[ir.STEP_OCV] == pytest.approx(3.85)
    assert discharge[ir.STEP_IR_START] == pytest.approx(0.15)
    assert discharge[ir.STEP_IR_END] == pytest.approx(0.1)
    assert discharge[ir.STEP_RELAXATION] == pytest.approx(2.6)
    assert discharge[ir.STEP_OCV] == pytest.approx(2.7)
    row = summary.iloc[0]
    assert row[ir.IR_START_CHARGE] == pytest.approx(0.1)
    assert row[ir.IR_END_CHARGE] == pytest.approx(0.1)
    assert row[ir.IR_START_DISCHARGE] == pytest.approx(0.15)
    assert row[ir.IR_END_DISCHARGE] == pytest.approx(0.1)
    assert row[ir.RELAXATION_CHARGE] == pytest.approx(3.9)
    assert row[ir.OCV_DISCHARGE] == pytest.approx(2.7)
    assert out.loc[out["step_type"] == "rest", ir.STEP_IR_START].isna().all()


def test_cv_keeps_start_on_cc_and_end_on_the_step_that_meets_rest():
    steps = _steps(
        _step(step_num=1, step_type="rest", datapoint_num_first=1, potential_last=3.0),
        _step(
            step_num=2,
            step_type="charge",
            datapoint_num_first=2,
            potential_first=3.2,
            potential_last=4.2,
            current_first=2.0,
            current_last=2.0,
        ),
        _step(
            step_num=3,
            step_type="cv_charge",
            datapoint_num_first=3,
            potential_first=4.2,
            potential_last=4.2,
            current_first=2.0,
            current_last=0.2,
        ),
        _step(step_num=4, step_type="rest", datapoint_num_first=4, potential_first=4.18, potential_last=4.1),
    )
    out, summary = ir.add_step_ir_frames(steps, _summary([1]))
    charge = out[out["step_type"] == "charge"].iloc[0]
    cv = out[out["step_type"] == "cv_charge"].iloc[0]
    assert charge[ir.STEP_IR_START] == pytest.approx(0.1)
    assert np.isnan(charge[ir.STEP_IR_END])
    assert np.isnan(cv[ir.STEP_IR_START])
    # (4.18 - 4.2) / (0 - 0.2) = 0.1
    assert cv[ir.STEP_IR_END] == pytest.approx(0.1)
    assert summary.iloc[0][ir.IR_START_CHARGE] == pytest.approx(0.1)
    assert summary.iloc[0][ir.IR_END_CHARGE] == pytest.approx(0.1)
    assert summary.iloc[0][ir.OCV_CHARGE] == pytest.approx(4.1)


def test_ir_pulse_between_rest_and_charge_blocks_that_side():
    steps = _steps(
        _step(step_num=1, step_type="rest", datapoint_num_first=1, potential_last=3.0),
        _step(
            step_num=2,
            step_type="ir",
            datapoint_num_first=2,
            potential_first=3.05,
            potential_last=3.05,
            current_first=0.0,
            current_last=0.0,
        ),
        _step(
            step_num=3,
            step_type="charge",
            datapoint_num_first=3,
            potential_first=3.2,
            potential_last=4.0,
            current_first=1.0,
            current_last=1.0,
        ),
        _step(step_num=4, step_type="rest", datapoint_num_first=4, potential_first=3.9, potential_last=3.8),
    )
    out, _ = ir.add_step_ir_frames(steps, None)
    charge = out[out["step_type"] == "charge"].iloc[0]
    assert np.isnan(charge[ir.STEP_IR_START])
    assert charge[ir.STEP_IR_END] == pytest.approx(0.1)


def test_rest_from_the_previous_cycle_counts():
    steps = _steps(
        _step(cycle_num=1, step_num=1, step_type="rest", datapoint_num_first=1, potential_last=3.5),
        _step(
            cycle_num=2,
            step_num=1,
            step_type="charge",
            datapoint_num_first=2,
            potential_first=3.7,
            potential_last=4.0,
            current_first=2.0,
            current_last=2.0,
        ),
    )
    out, summary = ir.add_step_ir_frames(steps, _summary([1, 2]))
    charge = out[out["step_type"] == "charge"].iloc[0]
    assert charge[ir.STEP_IR_START] == pytest.approx(0.1)
    cycle2 = summary[summary["cycle_num"] == 2].iloc[0]
    cycle1 = summary[summary["cycle_num"] == 1].iloc[0]
    assert cycle2[ir.IR_START_CHARGE] == pytest.approx(0.1)
    assert np.isnan(cycle1[ir.IR_START_CHARGE])


def test_tests_do_not_share_a_neighbour():
    steps = _steps(
        _step(test_id=1, step_type="rest", datapoint_num_first=1, potential_last=3.0),
        _step(
            test_id=2,
            step_type="charge",
            datapoint_num_first=1,
            potential_first=3.5,
            current_first=1.0,
            current_last=1.0,
        ),
    )
    out, summary = ir.add_step_ir_frames(steps, _summary([1, 1], test_id=[1, 2]))
    assert np.isnan(out.loc[out["test_id"] == 2, ir.STEP_IR_START].iloc[0])
    assert np.isnan(summary.loc[summary["test_id"] == 2, ir.IR_START_CHARGE].iloc[0])


def test_zero_current_change_is_missing():
    steps = _steps(
        _step(step_type="rest", datapoint_num_first=1, potential_last=3.0),
        _step(step_type="charge", datapoint_num_first=2, potential_first=3.1, current_first=0.0, current_last=0.0),
    )
    out, _ = ir.add_step_ir_frames(steps, None)
    assert np.isnan(out.loc[out["step_type"] == "charge", ir.STEP_IR_START].iloc[0])


def test_legacy_step_column_names():
    steps = pd.DataFrame(
        [
            {
                "cycle": 1,
                "type": "rest",
                "point_first": 1,
                "voltage_first": 3.0,
                "voltage_last": 3.0,
                "current_first": 0.0,
                "current_last": 0.0,
            },
            {
                "cycle": 1,
                "type": "discharge",
                "point_first": 2,
                "voltage_first": 2.8,
                "voltage_last": 2.5,
                "current_first": -0.5,
                "current_last": -0.5,
            },
        ]
    )
    summary = pd.DataFrame({"cycle_index": [1]})
    out, projected = ir.add_step_ir_frames(steps, summary)
    # (2.8 - 3.0) / (-0.5 - 0) = 0.4
    assert out.loc[out["type"] == "discharge", ir.STEP_IR_START].iloc[0] == pytest.approx(0.4)
    assert projected.iloc[0][ir.IR_START_DISCHARGE] == pytest.approx(0.4)


def test_summary_lab_test_id_does_not_hide_the_estimate():
    """A summary test_id that is not the step grouping key is not a join key."""
    steps = _steps(
        _step(test_id=0, step_type="rest", datapoint_num_first=1, potential_last=3.0),
        _step(
            test_id=0,
            step_num=2,
            step_type="charge",
            datapoint_num_first=2,
            potential_first=3.2,
            potential_last=4.0,
            current_first=1.0,
            current_last=1.0,
        ),
    )
    summary = _summary([1])
    summary["test_id"] = 1370
    _, projected = ir.add_step_ir_frames(steps, summary)
    assert projected.iloc[0][ir.IR_START_CHARGE] == pytest.approx(0.2)


def test_first_finite_jump_wins_when_the_opening_step_has_no_rest():
    steps = _steps(
        _step(
            step_num=1,
            step_type="charge",
            datapoint_num_first=1,
            potential_first=3.0,
            current_first=1.0,
            current_last=1.0,
        ),
        _step(step_num=2, step_type="rest", datapoint_num_first=2, potential_last=3.4),
        _step(
            step_num=3,
            step_type="charge",
            datapoint_num_first=3,
            potential_first=3.6,
            potential_last=4.0,
            current_first=1.0,
            current_last=1.0,
        ),
        _step(
            step_num=4,
            step_type="rest",
            datapoint_num_first=4,
            potential_first=3.9,
            potential_last=3.8,
        ),
    )
    _, summary = ir.add_step_ir_frames(steps, _summary([1]))
    # Opening charge has no preceding rest. The later charge does: (3.6-3.4)/1.
    assert summary.iloc[0][ir.IR_START_CHARGE] == pytest.approx(0.2)
    assert summary.iloc[0][ir.IR_END_CHARGE] == pytest.approx(0.1)


def test_several_tests_without_summary_test_id_raise():
    steps = _steps(
        _step(test_id=1, step_type="charge", current_first=1.0),
        _step(test_id=2, step_type="charge", current_first=1.0),
    )
    with pytest.raises(ValueError, match="test_id"):
        ir.add_step_ir_frames(steps, _summary([1, 1]))


def test_empty_steps_raise():
    with pytest.raises(ValueError, match="make_step_table"):
        ir.add_step_ir_frames(pd.DataFrame(), None)


def test_cell_method_leaves_existing_summary_columns():
    cell = CellpyCell(initialize=True)
    cell.data.steps = _steps(
        _step(step_type="rest", datapoint_num_first=1, potential_last=3.0),
        _step(
            step_num=2,
            step_type="charge",
            datapoint_num_first=2,
            potential_first=3.2,
            potential_last=4.0,
            current_first=1.0,
            current_last=1.0,
        ),
        _step(step_num=3, step_type="rest", datapoint_num_first=3, potential_first=3.9, potential_last=3.8),
    )
    cell.data.summary = _summary([1])
    cell.data.summary["ir_charge"] = 0.05
    cell.add_step_ir()
    assert cell.data.summary["ir_charge"].iloc[0] == pytest.approx(0.05)
    assert cell.data.summary[ir.IR_START_CHARGE].iloc[0] == pytest.approx(0.2)
    assert cell.data.summary[ir.IR_END_CHARGE].iloc[0] == pytest.approx(0.1)
    assert cell.add_step_ir() is cell


@pytest.mark.essential
def test_make_summary_calculate_ir_is_opt_in(rate_dataset):
    """Default summary columns stay put; the flag only adds the new ones."""
    cell = rate_dataset
    cell.make_summary()
    assert ir.IR_START_CHARGE not in cell.data.summary.columns
    assert ir.STEP_IR_START not in cell.data.steps.columns
    before = cell.data.summary.copy()
    cell.make_summary(calculate_ir=True)
    for column in ir.SUMMARY_IR_COLUMNS:
        assert column in cell.data.summary.columns
    for column in ir.STEP_IR_COLUMNS:
        assert column in cell.data.steps.columns
    pd.testing.assert_frame_equal(before, cell.data.summary[before.columns])
    assert cell.data.summary[ir.IR_START_CHARGE].notna().any()


def _unit_cell(voltage_unit, current_unit, v_factor, i_factor):
    """One rest-charge-rest cycle: 50 mV jump at 1 A, stored in the given raw units."""
    cell = CellpyCell(initialize=True)
    cell.data.raw_units["voltage"] = voltage_unit
    cell.data.raw_units["current"] = current_unit
    cell.data.steps = _steps(
        _step(step_type="rest", datapoint_num_first=1, potential_last=3.0 * v_factor),
        _step(
            step_num=2,
            step_type="charge",
            datapoint_num_first=2,
            potential_first=3.05 * v_factor,
            potential_last=4.0 * v_factor,
            current_first=1.0 * i_factor,
            current_last=1.0 * i_factor,
        ),
        _step(
            step_num=3,
            step_type="rest",
            datapoint_num_first=3,
            potential_first=3.98 * v_factor,
            potential_last=3.9 * v_factor,
        ),
    )
    cell.data.summary = _summary([1])
    return cell


@pytest.mark.parametrize(
    "voltage_unit, current_unit, v_factor, i_factor",
    [("V", "A", 1.0, 1.0), ("V", "mA", 1.0, 1000.0), ("mV", "mA", 1000.0, 1000.0)],
)
def test_ir_is_ohms_whatever_the_raw_units(voltage_unit, current_unit, v_factor, i_factor):
    """#1289: 50 mV / 1 A is 0.05 ohm for A/V, mA/V (Neware), and mA/mV (Maccor)."""
    cell = _unit_cell(voltage_unit, current_unit, v_factor, i_factor).add_step_ir()
    steps = cell.data.steps
    assert steps[ir.STEP_IR_START].iloc[1] == pytest.approx(0.05)
    assert steps[ir.STEP_IR_END].iloc[1] == pytest.approx(0.02)
    assert cell.data.summary[ir.IR_START_CHARGE].iloc[0] == pytest.approx(0.05)
    assert cell.data.summary[ir.IR_END_CHARGE].iloc[0] == pytest.approx(0.02)
    # The potentials stay in the step table's raw unit.
    assert cell.data.summary[ir.OCV_CHARGE].iloc[0] == pytest.approx(3.9 * v_factor)


def test_frame_helper_scales_default_to_volts_and_amperes():
    steps = _unit_cell("V", "mA", 1.0, 1000.0).data.steps
    raw, _ = ir.add_step_ir_frames(steps)
    scaled, _ = ir.add_step_ir_frames(steps, current_scale=0.001)
    assert raw[ir.STEP_IR_START].iloc[1] == pytest.approx(0.00005)
    assert scaled[ir.STEP_IR_START].iloc[1] == pytest.approx(0.05)


@pytest.mark.essential
def test_ndax_ir_is_ohms_on_every_path(parameters):
    """#1289: the Neware test file (mA) gives ohms from all three call sites."""
    import cellpy

    path = parameters.nw_nda_file_path
    cell = cellpy.get(path, instrument="neware_nda")
    assert cell.data.raw_units["current"] == "mA"
    cell.add_step_ir()
    steps = cell.data.steps.set_index("step_num")
    # rest ends at 0.200798 V, charge starts at 0.391861 V and 59.855747 mA.
    expected = (0.391861 - 0.200798) / 0.059855747
    assert steps.loc[2, ir.STEP_IR_START] == pytest.approx(expected, rel=1e-4)
    from_method = cell.data.summary[ir.IR_START_CHARGE].to_numpy()

    cell.make_summary(calculate_ir=True)
    np.testing.assert_allclose(cell.data.summary[ir.IR_START_CHARGE].to_numpy(), from_method)

    cell.refresh_after()
    np.testing.assert_allclose(cell.data.summary[ir.IR_START_CHARGE].to_numpy(), from_method)

    via_get = cellpy.get(path, instrument="neware_nda", summary_kwargs={"calculate_ir": True})
    np.testing.assert_allclose(via_get.data.summary[ir.IR_START_CHARGE].to_numpy(), from_method)
