"""Handing a cell to PyBaMM (`cellpy.exporters.pybamm`)."""

import logging
import sys

import numpy as np
import pandas as pd
import pytest

import cellpy
from cellpy.exporters import (
    to_pybamm_data,
    to_pybamm_drive_cycle,
    to_pybamm_experiment,
    to_pybamm_ocp,
    to_pybamm_steps,
)

from . import fdv

CYCLE = 2  # two charges, a rest, two discharges and a rest


@pytest.fixture(scope="module")
def full_cell():
    return cellpy.get(fdv.gitt_file_path)


def _cell(rows, **units):
    """Cell with raw rows of (cycle, step, time, step time, current, potential)."""
    c = cellpy.get(initialize=True)
    cols = c.schema.raw
    names = [cols.cycle_num, cols.step_num, cols.test_time, cols.step_time, cols.current, cols.potential]
    c.data.raw = pd.DataFrame(rows, columns=names)
    c.data.raw_units.update(units)
    return c


def _step(cycle, step, start, currents, potentials, every=10.0):
    """Rows of one step that is logged every ``every`` seconds."""
    return [
        (cycle, step, start + every * (i + 1), every * (i + 1), current, potential)
        for i, (current, potential) in enumerate(zip(currents, potentials, strict=True))
    ]


def test_data_has_the_units_and_signs_of_pybamm():
    c = _cell(
        [(1, 1, 5, 0, 0, 3000), (1, 2, 6, 1, 100, 3100), (1, 2, 7, 2, 100, 3200), (1, 3, 8, 1, -200, 3100)],
        current="mA",
        voltage="mV",
        time="h",
    )
    data = to_pybamm_data(c)
    assert list(data.columns) == [
        "Time [s]",
        "Current [A]",
        "Voltage [V]",
        "Discharge capacity [A.h]",
        "Cycle",
        "Step",
    ]
    np.testing.assert_allclose(data["Time [s]"], [0, 3600, 7200, 10800])
    np.testing.assert_allclose(data["Current [A]"], [0, -0.1, -0.1, 0.2])  # a charge is negative
    np.testing.assert_allclose(data["Voltage [V]"], [3.0, 3.1, 3.2, 3.1])
    np.testing.assert_allclose(data["Discharge capacity [A.h]"], [0, -0.05, -0.15, -0.1])


def test_capacity_is_the_integral_of_the_current(full_cell):
    data = to_pybamm_data(full_cell, cycles=CYCLE)
    integral = np.trapezoid(data["Current [A]"], data["Time [s]"]) / 3600
    assert data["Discharge capacity [A.h]"].iloc[-1] == pytest.approx(integral)
    # A step without load logs 3.5e-7 A here.
    assert (data.loc[data["Step"] == 6, "Current [A]"] == 0).all()


def test_drive_cycle_has_strictly_increasing_time():
    c = _cell([(1, 1, 0, 0, 1, 3), (1, 1, 1, 1, 1, 3), (1, 2, 1, 0, -1, 3), (1, 2, 2, 1, -1, 3)])
    drive_cycle = to_pybamm_drive_cycle(c)
    assert (np.diff(drive_cycle[:, 0]) > 0).all()
    # The jump in current at 1 s is kept.
    np.testing.assert_allclose(drive_cycle, [[0, -1], [1, -1], [1, 1], [2, 1]], atol=2e-6)


def test_cycles_that_are_not_next_to_each_other_are_joined():
    rows = [(1, 1, 0, 0, -1, 3), (1, 1, 10, 10, -1, 3)]
    rows += [(2, 1, 20, 10, 5, 3), (2, 1, 5000, 4990, 5, 3)]
    rows += [(3, 1, 5010, 10, -1, 3), (3, 1, 5020, 20, -1, 3)]
    data = to_pybamm_data(_cell(rows), cycles=[1, 3])
    assert data["Time [s]"].tolist() == [0, 10, 10, 20]
    np.testing.assert_allclose(data["Discharge capacity [A.h]"] * 3600, [0, 10, 10, 20])
    assert to_pybamm_data(_cell(rows), cycles=3)["Time [s]"].tolist() == [0, 10]
    for several in ({1, 3}, range(1, 4, 2), np.array([1, 3]), (n for n in (1, 3))):
        assert len(to_pybamm_data(_cell(rows), cycles=several)) == 4
    assert len(to_pybamm_data(_cell(rows), cycles=np.int64(3))) == 2


def test_steps_of_a_real_cycle(full_cell):
    assert to_pybamm_steps(full_cell, cycles=CYCLE) == [
        (
            "Charge at 0.0001808 A until 4.2 V",
            "Charge at 0.00007246 A until 4.2 V",
            "Rest for 1800 seconds",
            "Discharge at 0.0001805 A until 3 V",
            "Discharge at 0.00007245 A for 7200 seconds",
            "Rest for 900 seconds",
        )
    ]


def test_one_tuple_of_steps_for_each_cycle(full_cell):
    steps = to_pybamm_steps(full_cell, cycles=[1, 2])
    assert len(steps) == 2
    assert steps[0][0] == "Rest for 21600 seconds"


def test_how_a_step_is_read(caplog):
    rows = (
        _step(1, 1, 0, [0.0] * 3, [3.0, 3.01, 3.02])  # rest
        + _step(1, 2, 30, [1.0] * 4 + [1.0], [3.1, 3.4, 3.7, 4.0, 4.2], every=7.3)  # ended by voltage
        + _step(1, 3, 100, [1.0, 0.6, 0.3, 0.1], [4.2, 4.2, 4.2, 4.2], every=7.3)  # constant voltage
        + _step(1, 4, 200, [0.9, 0.5, 0.2], [4.2, 4.2, 4.2])  # constant voltage on a timer
        + [(1, 5, 300, 0.0, 0.5, 4.1)]  # a single point
        + _step(1, 6, 310, [-2.0] * 6, [4.0, 3.8, 3.6, 3.4, 3.2, 3.1])  # on a timer
        + _step(1, 7, 400, [-2.0, -1.0, -2.0], [3.0, 3.3, 3.0])  # neither
    )
    with caplog.at_level(logging.WARNING):
        steps = to_pybamm_steps(_cell(rows))
    assert steps == [
        (
            "Rest for 30 seconds",
            "Charge at 1 A until 4.2 V",
            "Hold at 4.2 V until 0.1 A",
            "Hold at 4.2 V for 30 seconds",
            "Discharge at 2 A for 60 seconds",
            "Discharge at 1.667 A for 30 seconds",
        )
    ]
    assert "step 7" in caplog.text


def test_small_numbers_are_written_without_exponent():
    rows = _step(1, 1, 0, [0.0000123456] * 3, [3.0, 3.5, 4.0], every=7.3)
    assert to_pybamm_steps(_cell(rows)) == [("Charge at 0.00001235 A until 4 V",)]


def test_step_duration_without_step_time():
    rows = _step(1, 1, 0, [0.0] * 4, [3.0] * 4)
    c = _cell(rows)
    c.data.raw = c.data.raw.drop(columns=c.schema.raw.step_time)
    assert to_pybamm_steps(c) == [("Rest for 30 seconds",)]

    # The time from the row before the step counts too.
    rows = _step(1, 1, 0, [0.0] * 3, [3.0] * 3) + _step(1, 2, 30, [1.0] * 3, [3.1, 3.2, 3.3])
    c = _cell(rows)
    c.data.raw = c.data.raw.drop(columns=c.schema.raw.step_time)
    assert to_pybamm_steps(c) == [("Rest for 20 seconds", "Charge at 1 A for 30 seconds")]


def test_ocp_against_stoichiometry():
    rows = (
        _step(1, 1, 0, [0.0, 0.0], [1.0, 1.0])
        + _step(1, 2, 20, [-1.0] * 5, [0.9, 0.5, 0.3, 0.2, 0.1])
        + _step(1, 3, 70, [0.0, 0.0], [0.15, 0.2])
        + _step(1, 4, 90, [1.0] * 3, [0.4, 0.7, 1.0])
    )
    c = _cell(rows)
    lithiation = to_pybamm_ocp(c, 1, "discharge", (0.0, 0.8), points=None)
    np.testing.assert_allclose(lithiation[:, 0], [0.0, 0.2, 0.4, 0.6, 0.8], atol=1e-12)
    np.testing.assert_allclose(lithiation[:, 1], [0.9, 0.5, 0.3, 0.2, 0.1])

    # A falling stoichiometry comes out in increasing order.
    delithiation = to_pybamm_ocp(c, 1, "charge", (0.8, 0.0), points=None)
    np.testing.assert_allclose(delithiation[:, 0], [0.0, 0.4, 0.8])
    np.testing.assert_allclose(delithiation[:, 1], [1.0, 0.7, 0.4])

    even = to_pybamm_ocp(c, 1, "discharge", (0.0, 0.8), points=9)
    np.testing.assert_allclose(even[:, 0], np.linspace(0, 0.8, 9))
    assert even[1, 1] == pytest.approx(0.7)


def test_ocp_leaves_out_a_rest_in_the_curve():
    rows = (
        _step(1, 1, 0, [-1.0, -1.0], [0.9, 0.7])
        + _step(1, 2, 20, [0.0] * 50, [0.8] * 50)
        + _step(1, 3, 520, [-1.0, -1.0], [0.5, 0.3])
    )
    ocp = to_pybamm_ocp(_cell(rows), 1, "discharge", (0.0, 1.0), points=None)
    np.testing.assert_allclose(np.diff(ocp[:, 0]), [1 / 3] * 3)


def test_unusable_selections_are_refused(full_cell):
    with pytest.raises(ValueError, match="no raw data"):
        to_pybamm_data(full_cell, cycles=999)
    with pytest.raises(ValueError, match="time goes backwards"):
        to_pybamm_data(_cell([(1, 1, 5, 0, 1, 3), (2, 1, 0, 0, 1, 3)]))
    with pytest.raises(ValueError, match="at least two points"):
        to_pybamm_drive_cycle(_cell([(1, 1, 0, 0, 1, 3)]))
    with pytest.raises(ValueError, match="more than one point"):
        to_pybamm_steps(_cell([(1, 1, 0, 0, 1, 3)]))
    with pytest.raises(ValueError, match="direction must be"):
        to_pybamm_ocp(full_cell, CYCLE, "up", (0, 1))
    with pytest.raises(ValueError, match="no charge current"):
        to_pybamm_ocp(_cell([(1, 1, 0, 0, -1, 3), (1, 1, 1, 1, -1, 3)]), 1, "charge", (0, 1))


def test_missing_pybamm_says_what_to_install(full_cell, monkeypatch):
    monkeypatch.setitem(sys.modules, "pybamm", None)
    with pytest.raises(ImportError, match="pip install pybamm"):
        to_pybamm_experiment(full_cell, CYCLE)


@pytest.fixture(scope="module")
def coin_cell_parameters(full_cell):
    """Chen2020 (a 5 Ah cell) with the electrode area of the 1 mAh coin cell."""
    pybamm = pytest.importorskip("pybamm")
    capacity = to_pybamm_data(full_cell, cycles=CYCLE)["Discharge capacity [A.h]"]
    params = pybamm.ParameterValues("Chen2020")
    params["Electrode width [m]"] *= (capacity.max() - capacity.min()) / 5.0
    params["Upper voltage cut-off [V]"] = 4.4
    return params


def test_pybamm_runs_the_measured_current(full_cell, coin_cell_parameters):
    pybamm = pytest.importorskip("pybamm")
    measured = to_pybamm_data(full_cell, cycles=CYCLE)
    load = pybamm.step.current(to_pybamm_drive_cycle(full_cell, cycles=CYCLE))
    sim = pybamm.Simulation(
        pybamm.lithium_ion.SPMe(), parameter_values=coin_cell_parameters, experiment=pybamm.Experiment([load])
    )
    solution = sim.solve(initial_soc=f"{measured['Voltage [V]'].iloc[0]} V")

    seconds = measured["Time [s]"].to_numpy()
    assert solution.t[-1] == pytest.approx(seconds[-1])
    np.testing.assert_allclose(solution["Current [A]"](seconds), measured["Current [A]"], atol=1e-9)
    assert solution["Discharge capacity [A.h]"](seconds[-1]) == pytest.approx(
        measured["Discharge capacity [A.h]"].iloc[-1], rel=1e-3
    )


def test_pybamm_runs_the_experiment(full_cell, coin_cell_parameters):
    pybamm = pytest.importorskip("pybamm")
    experiment = to_pybamm_experiment(full_cell, cycles=CYCLE, period="60 seconds")
    sim = pybamm.Simulation(pybamm.lithium_ion.SPMe(), parameter_values=coin_cell_parameters, experiment=experiment)
    solution = sim.solve(initial_soc="3.22 V")
    durations = [step.t[-1] - step.t[0] for step in solution.cycles[0].steps]
    assert len(durations) == 6
    assert durations[2] == pytest.approx(1800)
    assert durations[4] == pytest.approx(7200)


def test_pybamm_takes_the_ocp():
    pybamm = pytest.importorskip("pybamm")
    ocp = to_pybamm_ocp(cellpy.get(fdv.cellpy_file_path), 2, "discharge", (0.02, 0.9))

    def measured_ocp(sto):
        return pybamm.Interpolant(ocp[:, 0], ocp[:, 1], sto, name="measured_ocp")

    params = pybamm.ParameterValues("Chen2020")
    params["Negative electrode OCP [V]"] = measured_ocp
    solution = pybamm.Simulation(pybamm.lithium_ion.SPM(), parameter_values=params).solve([0, 600])
    assert np.isfinite(solution["Voltage [V]"].entries).all()
