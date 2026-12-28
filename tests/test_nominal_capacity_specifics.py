"""The absolute nominal capacity is worked out in one place, whoever asks for it (#1431)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

import cellpy
from cellpy.readers import summaries

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"

#: The three ways to get columns that depend on the absolute nominal capacity.
USERS = {
    "steps": lambda cell, **options: cell.make_step_table(**options),
    "summary": lambda cell, **options: cell.make_summary(**options),
    "refresh": lambda cell, **options: summaries.refresh_scaled_summary_columns(cell, **options),
}


@pytest.fixture(scope="module")
def loaded_cell():
    return cellpy.get(PEC_FILE, instrument="pec_csv", mass=2.0, nom_cap_specifics="gravimetric", testing=True)


@pytest.fixture
def cell(loaded_cell):
    return copy.deepcopy(loaded_cell)


@pytest.fixture(params=USERS)
def use_nominal_capacity(request):
    return USERS[request.param]


@pytest.mark.parametrize("specifics", ["per_mole", ""])
def test_unknown_specifics_give_the_same_error_everywhere(cell, use_nominal_capacity, specifics):
    with pytest.raises(ValueError, match=f"Unknown nom_cap_specifics: '{specifics}'"):
        use_nominal_capacity(cell, nom_cap_specifics=specifics)


def test_volumetric_is_not_implemented_anywhere(cell, use_nominal_capacity):
    cell.nom_cap_specifics = "volumetric"

    with pytest.raises(NotImplementedError, match="volumetric"):
        use_nominal_capacity(cell)


def test_a_cell_without_specifics_is_gravimetric_everywhere(cell, use_nominal_capacity):
    expected = copy.deepcopy(cell)
    use_nominal_capacity(expected, nom_cap_specifics="gravimetric")
    cell.data.meta_common.nom_cap_specifics = None

    use_nominal_capacity(cell)

    assert cell.data.steps.equals(expected.data.steps)
    assert cell.data.summary.equals(expected.data.summary)


@pytest.mark.parametrize("mass", [0, None])
def test_step_c_rates_use_1_mg_when_the_cell_has_no_mass(cell, mass):
    """As ``make_summary`` and the refresh do."""
    expected = copy.deepcopy(cell)
    expected.data.mass = 1.0
    cell.data.mass = mass

    assert cell.make_step_table().data.steps.equals(expected.make_step_table().data.steps)


def test_steps_without_c_rates_do_not_need_the_nominal_capacity(cell):
    cell.make_step_table(add_c_rate=False, nom_cap_specifics="per_mole")
