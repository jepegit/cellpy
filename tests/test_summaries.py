"""Summaries are made, refreshed and extended by ``readers/summaries.py`` (#1431)."""

from __future__ import annotations

import ast
import copy
import inspect
import textwrap
from pathlib import Path

import pytest

import cellpy
from cellpy.readers import cellreader, summaries

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"

PUBLIC_FUNCTIONS = [
    "add_energy_columns",
    "add_soc",
    "add_step_ir",
    "add_to_summary",
    "apply_counter_resets",
    "filtered_summary",
    "inspect_nominal_capacity",
    "make_summary",
    "refresh_after",
    "reset_counters_at",
]


@pytest.fixture(scope="module")
def loaded_cell():
    return cellpy.get(PEC_FILE, instrument="pec_csv", mass=2.0, testing=True)


@pytest.fixture
def cell(loaded_cell):
    return copy.deepcopy(loaded_cell)


@pytest.mark.parametrize("name", PUBLIC_FUNCTIONS)
def test_method_and_function_have_the_same_options(name):
    """An option added to one of them only would be ignored or refused."""

    def options(function):
        parameters = list(inspect.signature(function).parameters.values())[1:]
        return [(parameter.name, parameter.kind, parameter.default) for parameter in parameters]

    assert options(getattr(cellreader.CellpyCell, name)) == options(getattr(summaries, name))


@pytest.mark.parametrize("name", PUBLIC_FUNCTIONS)
def test_method_passes_every_option_on(name):
    """A thin method that forgets an option would silently use its default."""
    method = getattr(cellreader.CellpyCell, name)
    call = ast.parse(textwrap.dedent(inspect.getsource(method))).body[0].body[-1].value
    passed = {ast.unparse(argument) for argument in call.args}
    passed |= {ast.unparse(keyword.value) for keyword in call.keywords}

    assert set(inspect.signature(method).parameters) <= passed


@pytest.mark.parametrize("name", ["SUMMARY_META_DEPENDENCIES", "normalize_summary_meta_fields", "DIGITS_C_RATE"])
def test_names_that_apps_import_from_cellreader_are_still_there(name):
    assert getattr(cellreader, name) is getattr(summaries, name)


def test_a_new_mass_changes_the_gravimetric_columns_only(cell):
    columns = cell.schema.summary
    gravimetric = f"{columns.charge_capacity}_gravimetric"
    before = cell.data.summary.copy()
    cell.mass = 4.0

    summaries.refresh_after(cell, "mass")

    assert cell.data.summary[gravimetric].tolist() == pytest.approx((before[gravimetric] / 2).tolist())
    assert cell.data.summary[columns.charge_capacity].equals(before[columns.charge_capacity])


def test_counter_reset_warning_points_at_the_caller(cell):
    steps, columns = cell.data.steps, cell.schema.steps
    discharge = steps[steps[columns.step_type] == "discharge"].iloc[0]
    # The cut is one step after the discharge, so that there is something to subtract.
    after = steps[(steps[columns.cycle_num] == discharge[columns.cycle_num]) & (steps.index > discharge.name)].iloc[0]
    cut = tuple(int(after[column]) for column in (columns.test_id, columns.cycle_num, columns.step_num))

    with pytest.warns(match="counter") as caught:
        cell.reset_counters_at([cut])

    assert caught[0].filename == __file__
