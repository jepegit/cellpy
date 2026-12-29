"""Handing a cell to ampworks (`cellpy.exporters.to_ampworks`)."""

import sys

import numpy as np
import pandas as pd
import pytest

import cellpy
from cellpy.exporters import to_ampworks
from cellpy.exporters.ampworks import _ampworks_frame

from . import fdv

GITT_CYCLE = 5  # charge and discharge pulses of 180 s, with 900 s rests


@pytest.fixture(scope="module")
def gitt_cell():
    return cellpy.get(fdv.gitt_file_path)


def _cell(rows, **units):
    """Cell with raw rows of (cycle, time, current, potential, charge counter, discharge counter)."""
    c = cellpy.get(initialize=True)
    cols = c.schema.raw
    names = [
        cols.cycle_num,
        cols.test_time,
        cols.current,
        cols.potential,
        cols.cumulative_charge_capacity,
        cols.cumulative_discharge_capacity,
    ]
    c.data.raw = pd.DataFrame(rows, columns=names).assign(**{cols.step_num: 1})
    c.data.raw_units.update(units)
    return c


def test_one_direction_of_a_gitt_cycle(gitt_cell):
    charge = _ampworks_frame(gitt_cell, GITT_CYCLE, "charge")
    discharge = _ampworks_frame(gitt_cell, GITT_CYCLE, "discharge")

    assert set(charge["State"]) == {"C", "R"}
    assert set(discharge["State"]) == {"D", "R"}
    assert (charge["Amps"] >= 0).all()
    # A step without load logs 3.5e-7 A here; as current it would be a pulse.
    assert set(charge.loc[charge["Amps"] == 0, "Step"]) >= {5}
    for part in (charge, discharge):
        assert part["State"].iloc[-1] == "R"  # ampworks drops a pulse with no rest after it
        assert part["Seconds"].iloc[0] == 0
        assert part["Ah"].iloc[0] == 0
        integral = abs(np.trapezoid(part["Amps"], part["Seconds"])) / 3600
        assert part["Ah"].iloc[-1] == pytest.approx(integral, rel=0.01)
    assert (charge["SOC"].iloc[0], charge["SOC"].iloc[-1]) == (0, 1)
    assert (discharge["SOC"].iloc[0], discharge["SOC"].iloc[-1]) == (1, 0)


def test_units_are_converted():
    c = _cell(
        [(1, 0, 0, 3000, 0, 0), (1, 1, 100, 3100, 50, 0), (1, 2, 100, 3200, 150, 0)],
        current="mA",
        voltage="mV",
        time="h",
        charge="mAh",
    )
    frame = _ampworks_frame(c, None, "charge")
    np.testing.assert_allclose(frame["Seconds"], [0, 3600, 7200])
    np.testing.assert_allclose(frame["Amps"], [0, 0.1, 0.1])
    np.testing.assert_allclose(frame["Volts"], [3.0, 3.1, 3.2])
    np.testing.assert_allclose(frame["Ah"], [0, 0.05, 0.15])


def test_capacity_runs_on_over_a_counter_that_restarts():
    c = _cell([(1, 0, 1, 3, 0, 9), (1, 1, 1, 3.1, 2, 9), (2, 2, 1, 3.2, 1, 0), (2, 3, 1, 3.3, 3, 0)])
    assert _ampworks_frame(c, [1, 2], "charge")["Ah"].tolist() == [0, 2, 3, 5]


def test_a_small_dip_in_the_counter_adds_no_capacity():
    c = _cell([(1, t, 1, 3, q, 0) for t, q in enumerate([0, 2, 1.9, 2.5, 3])])
    assert _ampworks_frame(c, 1, "charge")["Ah"].tolist() == [0, 2, 2, 2.5, 3]


def test_without_rests_time_and_capacity_start_at_the_first_row_with_current():
    c = _cell([(1, 0, 0, 3, 0, 0), (1, 5, 1, 3, 1, 0), (1, 6, 1, 3.1, 2, 0), (1, 7, 1, 3.2, 3, 0), (1, 8, 0, 3, 3, 0)])
    frame = _ampworks_frame(c, 1, "charge", rests=False)
    assert frame["Seconds"].tolist() == [0, 1, 2]
    assert frame["Ah"].tolist() == [0, 1, 2]
    assert frame["SOC"].tolist() == [0, 0.5, 1]


def test_capacity_that_the_loader_books_on_the_other_counter():
    c = _cell([(1, 0, 1, 3, 0, 0), (1, 1, 1, 3.1, 0, 2)])
    assert _ampworks_frame(c, 1, "charge")["Ah"].tolist() == [0, 2]


def test_zero_below_and_rests():
    c = _cell([(1, 0, 0.01, 3, 0, 0), (1, 1, 1, 3.1, 1, 0), (1, 2, 1, 3.2, 2, 0)])
    assert _ampworks_frame(c, 1, None)["State"].tolist() == ["C", "C", "C"]
    assert _ampworks_frame(c, 1, None, zero_below=0.1)["State"].tolist() == ["R", "C", "C"]
    assert len(_ampworks_frame(c, 1, None, zero_below=0.1, rests=False)) == 2


def test_unusable_selections_are_refused(gitt_cell):
    with pytest.raises(ValueError, match="interrupted"):
        _ampworks_frame(gitt_cell, [4, 5], "charge")
    with pytest.raises(ValueError, match="no raw data"):
        _ampworks_frame(gitt_cell, 999, None)
    with pytest.raises(ValueError, match="direction must be"):
        _ampworks_frame(gitt_cell, 5, "up")
    with pytest.raises(ValueError, match="no charge current"):
        _ampworks_frame(_cell([(1, 0, 0, 3, 0, 0), (1, 1, -1, 3, 0, 1)]), 1, "charge")
    with pytest.raises(ValueError, match="no charge capacity"):
        _ampworks_frame(_cell([(1, 0, 0, 3, 0, 0), (1, 1, 1, 3, 1, 0)]), 1, "charge", rests=False)
    with pytest.raises(ValueError, match="time goes backwards"):
        _ampworks_frame(_cell([(1, 5, 1, 3, 0, 0), (2, 0, 1, 3, 1, 0)]), None, None)


def test_missing_ampworks_says_what_to_install(gitt_cell, monkeypatch):
    monkeypatch.setitem(sys.modules, "ampworks", None)
    with pytest.raises(ImportError, match="pip install ampworks"):
        to_ampworks(gitt_cell, GITT_CYCLE, "charge")


@pytest.mark.parametrize("direction", ["charge", "discharge"])
def test_ampworks_gitt_takes_the_data(gitt_cell, direction):
    amp = pytest.importorskip("ampworks")
    params = amp.gitt.extract_params(to_ampworks(gitt_cell, GITT_CYCLE, direction), 1.8e-6)
    assert len(params) > 90
    assert params.notna().all(axis=None)
    assert params["Eeq"].between(3.0, 4.2).all()
