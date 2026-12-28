"""Step tables are made by ``readers/step_tables.py`` (#1431)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

import cellpy
from cellpy.readers import step_tables

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"


@pytest.fixture(scope="module")
def loaded_cell():
    return cellpy.get(PEC_FILE, instrument="pec_csv", mass=2.0, testing=True)


@pytest.fixture
def cell(loaded_cell):
    return copy.deepcopy(loaded_cell)


def _write_specifications(cell, path, leave_out=()):
    """Write a specification file where every step of ``cell`` is a charge step."""
    columns = cell.schema.steps
    specifications = cell.data.steps[[columns.cycle_num, columns.step_num]].drop_duplicates()
    specifications.columns = ["cycle", "step"]
    specifications["type"] = "charge"
    specifications.drop(columns=list(leave_out)).to_csv(path, sep=cellpy.config.reader.sep, index=False)


def test_specifications_from_a_file_set_the_step_types(cell, tmp_path):
    path = tmp_path / "steps.csv"
    _write_specifications(cell, path)
    assert set(cell.data.steps[cell.schema.steps.step_type]) != {"charge"}

    step_tables.load_step_specifications(cell, path)

    assert set(cell.data.steps[cell.schema.steps.step_type]) == {"charge"}


@pytest.mark.parametrize("column", ["cycle", "step", "type"])
def test_specifications_without_a_needed_column_are_refused(cell, tmp_path, column):
    path = tmp_path / "steps.csv"
    _write_specifications(cell, path, leave_out=[column])

    with pytest.raises(IOError):
        step_tables.load_step_specifications(cell, path)


@pytest.mark.parametrize("simple", [True, False])
def test_a_step_table_that_lacks_the_last_cycle_is_not_valid(cell, simple):
    assert step_tables.validate_step_table(cell, simple=simple)

    cycle_num = cell.data.steps[cell.schema.steps.cycle_num]
    cell.data.steps = cell.data.steps[cycle_num < cycle_num.max()]

    assert not step_tables.validate_step_table(cell, simple=simple)


def test_a_step_table_from_a_data_point_is_returned_and_not_stored(cell):
    before = cell.data.steps.copy()
    data_point = int(cell.data.raw[cell.schema.raw.datapoint_num].iloc[-5])

    steps = step_tables.make_step_table(cell, from_data_point=data_point)

    assert 0 < len(steps) < len(before)
    assert cell.data.steps.equals(before)
