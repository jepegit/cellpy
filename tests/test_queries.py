"""Raw data, step numbers and rates are read by ``readers/queries.py`` (#1434)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

import cellpy
from cellpy.readers import queries

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"


@pytest.fixture(scope="module")
def loaded_cell():
    return cellpy.get(PEC_FILE, instrument="pec_csv", mass=2.0, testing=True)


@pytest.fixture
def cell(loaded_cell):
    return copy.deepcopy(loaded_cell)


def test_step_numbers_are_those_of_the_step_table(cell):
    steps, columns = cell.data.steps, cell.schema.steps
    cycle = int(steps.loc[steps[columns.step_type] == "discharge", columns.cycle_num].iloc[0])
    of_type = (steps[columns.step_type] == "discharge") & (steps[columns.cycle_num] == cycle)

    found = queries.get_step_numbers(cell, "discharge", allctypes=False, cycle_number=cycle)

    assert found == {cycle: steps.loc[of_type, columns.step_num].tolist()}


def test_missing_step_table_is_made_only_when_asked_for(cell):
    cell.data.steps = cell.data.steps.head(0)
    cell.force_step_table_creation = cell.force_all = False

    assert queries.get_step_numbers(cell) is None
    assert not cell.data.has_steps

    cell.force_step_table_creation = True

    assert queries.get_step_numbers(cell)
    assert cell.data.has_steps


def test_one_column_for_one_step(cell):
    columns, raw = cell.schema.raw, cell.data.raw
    cycle, step = (int(raw[name].iloc[0]) for name in (columns.cycle_num, columns.step_num))
    expected = raw.loc[(raw[columns.cycle_num] == cycle) & (raw[columns.step_num] == step), columns.potential]

    assert queries.sget_voltage(cell, cycle, step).tolist() == expected.tolist()


def test_selection_without_rows_is_none(cell):
    assert queries.select_step(cell, 9999, 1) is None
    assert queries.is_empty_array(None)


def test_additional_headers_are_added_after_the_others(cell):
    columns = cell.schema.raw

    frame = cell.get_raw(columns.potential, cycle=1, additional_headers=[columns.current])

    assert frame.columns.tolist() == [columns.cycle_num, columns.potential, columns.current]
