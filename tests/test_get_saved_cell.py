"""``cellpy.get("x.cellpy", mass=...)``: the saved summary has to follow the new settings."""

from __future__ import annotations

from pathlib import Path

import pytest

import cellpy
from cellpy.batch.policy import CellSpec
from cellpy.batch.runner import load_cell
from cellpy.readers.test_meta import TestMeta as MetaOfOneTest  # pytest collects Test* names

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"
SAVED = dict(mass=2.0, nominal_capacity=3.0, nom_cap_specifics="gravimetric")
GRAVIMETRIC = "discharge_capacity_gravimetric"


def read_raw_file(**settings):
    return cellpy.get(PEC_FILE, instrument="pec_csv", testing=True, **{**SAVED, **settings})


@pytest.fixture
def saved_file(tmp_path):
    return save(read_raw_file(), tmp_path / "saved.cellpy")


def save(cell, path):
    cell.save(path, force=True)  # also without a summary
    return path


def assert_same_numbers(actual, expected):
    for column in expected.select_dtypes("number"):
        assert actual[column].tolist() == pytest.approx(expected[column].tolist(), nan_ok=True), column


@pytest.mark.parametrize(
    "setting",
    [
        dict(mass=4.0),
        dict(mass="4 mg"),
        dict(area=3.0),
        dict(nominal_capacity=5.0),
        dict(nominal_capacity=5.0, nom_cap_specifics="areal"),
        dict(cycle_mode="anode"),
        dict(cycle_mode="anode", nominal_capacity=5.0),
        dict(units={"charge": "Ah"}),
        dict(mass=4.0, units={"mass": "ug"}),
    ],
)
def test_new_settings_give_the_same_summary_as_reading_the_raw_file(saved_file, setting):
    cell = cellpy.get(saved_file, testing=True, **setting)

    expected = read_raw_file(**setting)
    assert set(cell.data.summary.columns) == set(expected.data.summary.columns)
    assert_same_numbers(cell.data.summary, expected.data.summary)
    assert_same_numbers(cell.data.steps, expected.data.steps)


@pytest.mark.parametrize("setting", [dict(mass=4.0), dict(cycle_mode="anode")])
def test_what_the_user_added_is_kept(tmp_path, setting):
    """Steps corrected by hand, and optional summary columns."""
    cell = read_raw_file(summary_kwargs={"calculate_energy": True})
    cell.data.steps.loc[0, "step_type"] = "corrected"
    saved_file = save(cell, tmp_path / "saved.cellpy")

    reopened = cellpy.get(saved_file, testing=True, **setting)

    assert reopened.data.steps.loc[0, "step_type"] == "corrected"
    assert set(reopened.data.summary.columns) == set(cell.data.summary.columns)


@pytest.mark.parametrize("setting", [dict(), dict(mass=2.0), dict(mass=4.0, auto_summary=False)])
def test_saved_summary_is_kept(saved_file, setting):
    """No new settings, or a new summary is switched off."""
    cell = cellpy.get(saved_file, testing=True, **setting)

    assert cell.data.summary[GRAVIMETRIC].tolist() == read_raw_file().data.summary[GRAVIMETRIC].tolist()


def test_new_mass_without_the_raw_rows(saved_file):
    cell = cellpy.get(saved_file, load_raw=False, mass=4.0, testing=True)

    assert cell.data.raw.empty
    assert_same_numbers(cell.data.summary, read_raw_file(mass=4.0).data.summary)


def test_new_cycle_mode_without_the_raw_rows_gives_a_warning(saved_file):
    with pytest.warns(UserWarning, match="no raw rows") as caught:
        cellpy.get(saved_file, load_raw=False, cycle_mode="anode", testing=True)

    assert __file__ in [entry.filename for entry in caught if "no raw rows" in str(entry.message)]


def test_old_summary_is_kept_with_a_warning_when_the_units_are_not_stored(tmp_path):
    """An HDF5 file does not store the units, so this cell cannot make a new summary."""
    cell = read_raw_file(nom_cap_specifics="absolute")
    saved_file = save(cell, tmp_path / "saved.h5")

    with pytest.warns(UserWarning, match="made with the old settings") as caught:
        reopened = cellpy.get(saved_file, mass=4.0, testing=True)

    assert __file__ in [entry.filename for entry in caught if "old settings" in str(entry.message)]
    assert reopened.mass == 4.0
    assert_same_numbers(reopened.data.summary, cell.data.summary)


def test_merged_tests_with_different_cycle_modes_still_open(tmp_path):
    """No summary can be made for them, so the saved one is kept, with a warning."""
    cell = read_raw_file()
    cell.data.raw.loc[cell.data.raw["cycle_num"] == 3, "test_id"] = 1
    cell.data.set_test_meta(MetaOfOneTest(test_id=1, cycle_mode="anode"))
    saved_file = save(cell, tmp_path / "saved.cellpy")

    with pytest.warns(UserWarning, match="different cycle_modes"):
        reopened = cellpy.get(saved_file, mass=4.0, testing=True)

    assert_same_numbers(reopened.data.summary, cell.data.summary)


def test_cell_without_a_summary_still_opens_without_one(tmp_path):
    saved_file = save(read_raw_file(auto_summary=False), tmp_path / "saved.cellpy")

    assert cellpy.get(saved_file, mass=4.0, testing=True).data.summary.empty


def test_batch_uses_the_mass_in_the_journal(saved_file):
    """A mass corrected in the journal reaches the summary of a saved cell."""
    result = load_cell(CellSpec("pec", cellpy_file=str(saved_file), mass=4.0))

    assert result.source == "cellpy"
    assert_same_numbers(result.cell.data.summary, read_raw_file(mass=4.0).data.summary)
