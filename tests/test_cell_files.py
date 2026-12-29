"""Cellpy files are loaded, saved and checked by ``readers/cell_files.py`` (#1434)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

import cellpy
from cellpy.internals.connections import OtherPath
from cellpy.readers import cell_files
from cellpy.readers.cellreader import CellpyCell

pytestmark = pytest.mark.essential

PEC_FILE = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec.csv"


@pytest.fixture(scope="module")
def loaded_cell():
    return cellpy.get(PEC_FILE, instrument="pec_csv", mass=2.0, testing=True)


@pytest.fixture
def cell(loaded_cell):
    return copy.deepcopy(loaded_cell)


@pytest.fixture
def cellpy_file(cell, tmp_path):
    path = tmp_path / "pec.cellpy"
    cell_files.save(cell, path)
    return path


def test_saved_cell_is_loaded_back(cell, cellpy_file):
    reopened = CellpyCell()

    assert cell_files.load(reopened, cellpy_file) is reopened
    assert reopened.data.summary.equals(cell.data.summary)
    assert reopened.cell_name == cell.cell_name


def test_existing_file_is_kept_when_overwrite_is_off(cell, cellpy_file):
    before = cellpy_file.read_bytes()
    cell.mass = 4.0

    cell_files.save(cell, cellpy_file, overwrite=False)

    assert cellpy_file.read_bytes() == before


def test_cell_without_summary_is_saved_only_when_asked_for(cell, tmp_path):
    cell.data.summary = cell.data.summary.head(0)
    cell.ensure_summary_table = False
    path = tmp_path / "no_summary.cellpy"

    cell_files.save(cell, path)
    assert not path.exists()

    cell_files.save(cell, path, force=True)
    assert path.exists()


def test_a_changed_raw_file_is_found(cell, tmp_path, monkeypatch):
    cellpy_file = tmp_path / "pec.h5"
    cell_files.save(cell, cellpy_file)
    raw_file = OtherPath(PEC_FILE)
    cell.filestatuschecker = "size"
    assert cell_files.check_file_ids(cell, [raw_file], cellpy_file) is True

    recorded = cell_files._cellpy_file_ids(cell, cellpy_file)
    changed = {name: size - 1 for name, size in recorded.items()}
    monkeypatch.setattr(cell_files, "_cellpy_file_ids", lambda *_: changed)

    assert cell_files.check_file_ids(cell, [raw_file], cellpy_file) is False
    assert cell_files.check_file_ids(cell, [raw_file], cellpy_file, detailed=True) == {PEC_FILE.name: False}


def test_missing_cellpy_file_needs_an_update(cell, tmp_path):
    assert cell_files.check_file_ids(cell, [OtherPath(PEC_FILE)], tmp_path / "none.cellpy") is False


def test_only_existing_folders_are_set(cell, tmp_path):
    before = cell.raw_datadir

    cell_files.set_raw_datadir(cell, str(tmp_path / "none"))
    assert cell.raw_datadir == before

    cell_files.set_raw_datadir(cell, str(tmp_path))
    assert cell.raw_datadir == str(tmp_path)


def test_empty_cell_is_empty(cell):
    assert CellpyCell().empty
    assert not cell.empty
