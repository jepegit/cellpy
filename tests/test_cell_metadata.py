"""Names, metadata and units are handled by ``readers/cell_metadata.py`` (#1434)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

import cellpy
from cellpy.exceptions import NoDataFound
from cellpy.readers import cell_metadata
from cellpy.readers.cellreader import CellpyCell

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"


@pytest.fixture(scope="module")
def loaded_cell():
    return cellpy.get(PEC_FILE, instrument="pec_csv", mass=2.0, testing=True)


@pytest.fixture
def cell(loaded_cell):
    return copy.deepcopy(loaded_cell)


def test_value_with_a_unit_also_sets_the_unit(cell):
    assert cell_metadata.parse_cellpy_unit(cell, "3 g", "mass") == 3
    assert cell.cellpy_units.mass == "g"


def test_plain_number_keeps_the_unit(cell):
    before = cell.cellpy_units.mass

    assert cell_metadata.parse_cellpy_unit(cell, 3, "mass") == 3
    assert cell.cellpy_units.mass == before


@pytest.mark.parametrize(
    "nominal_capacity, specifics",
    [("350 mAh/g", "gravimetric"), ("2 Ah/m**2", "areal"), ("2.5 Ah", "absolute"), (350, None), ("3 g", None)],
)
def test_unit_of_the_nominal_capacity_says_what_it_is_per(nominal_capacity, specifics):
    assert cell_metadata.nom_cap_specifics_from_unit(nominal_capacity) == specifics


def test_unknown_nom_cap_specifics_changes_nothing(cell):
    before = cell.nom_cap_specifics, cell.cellpy_units.nominal_capacity

    cell_metadata.set_nom_cap_specifics(cell, "per_kilometre")

    assert (cell.nom_cap_specifics, cell.cellpy_units.nominal_capacity) == before


def test_naming_a_copy_does_not_rename_the_original(cell):
    name = cell.data.cell_name
    new_cell = CellpyCell.vacant(cell)
    assert new_cell.data.mass == cell.data.mass

    new_cell.cell_name = "copy"

    assert cell.data.cell_name == name


def test_conversion_without_data_says_what_is_missing():
    with pytest.raises(NoDataFound, match="unit to convert from"):
        cell_metadata.to_cellpy_unit(CellpyCell(), 1.0, "mass")


def test_mass_of_zero_gives_nan(cell):
    converter = cell_metadata.get_converter_to_specific(cell, value=0, mode="gravimetric")

    assert converter != converter
