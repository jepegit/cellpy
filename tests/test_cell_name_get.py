"""``cellpy.get(cell_name=)`` names the cell and stores that name (#1255)."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

import cellpy
from cellpy.exceptions import NoDataFound
from cellpy.readers import cell_metadata
from cellpy.readers.cellreader import CellpyCell
from cellpy.readers.streaming import build_cellpy_file

pytestmark = pytest.mark.essential

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
CUSTOM_CSV = DATA / "custom_data_001.csv"
CUSTOM_YML = DATA / "custom_instrument_001.yml"
RAW_KWARGS = dict(
    instrument_file=str(CUSTOM_YML),
    testing=True,
)


def test_get_signature_accepts_cell_name():
    assert "cell_name" in inspect.signature(cellpy.get).parameters


def test_get_names_an_empty_cell():
    empty = cellpy.get(testing=True, cell_name="SAL_010")
    assert empty.cell_name == "SAL_010"

    initialized = cellpy.get(
        testing=True, initialize=True, cell_name="SAL_010"
    )
    assert initialized.cell_name == "SAL_010"
    assert initialized.data.cell_name == "SAL_010"


def test_omitted_cell_name_stays_the_filename():
    loaded = cellpy.get(CUSTOM_CSV, **RAW_KWARGS)
    assert loaded.cell_name == "custom_data_001"


def test_get_cell_name_wins_over_the_filename_and_is_stored(tmp_path):
    loaded = cellpy.get(CUSTOM_CSV, cell_name="SAL_010", **RAW_KWARGS)
    assert loaded.cell_name == "SAL_010"
    assert loaded.data.cell_name == "SAL_010"

    path = tmp_path / "named.cellpy"
    loaded.save(path)
    reloaded = cellpy.get(path, testing=True)
    assert reloaded.cell_name == "SAL_010"
    assert reloaded.data.cell_name == "SAL_010"

    renamed = cellpy.get(path, cell_name="WANTED", testing=True)
    assert renamed.cell_name == "WANTED"
    assert renamed.data.cell_name == "WANTED"
    again = tmp_path / "renamed.cellpy"
    renamed.save(again)
    assert cellpy.get(again, testing=True).cell_name == "WANTED"


def test_get_does_not_forward_cell_name(monkeypatch, tmp_path):
    seen = []
    real_from_raw = CellpyCell.from_raw
    real_set_instrument = CellpyCell.set_instrument
    real_load = CellpyCell.load

    def from_raw(self, *args, **kwargs):
        seen.append(("from_raw", kwargs))
        return real_from_raw(self, *args, **kwargs)

    def set_instrument(self, *args, **kwargs):
        seen.append(("set_instrument", kwargs))
        return real_set_instrument(self, *args, **kwargs)

    def load(self, *args, **kwargs):
        seen.append(("load", kwargs))
        return real_load(self, *args, **kwargs)

    monkeypatch.setattr(CellpyCell, "from_raw", from_raw)
    monkeypatch.setattr(CellpyCell, "set_instrument", set_instrument)
    monkeypatch.setattr(CellpyCell, "load", load)

    cellpy.get(CUSTOM_CSV, cell_name="SAL_010", **RAW_KWARGS)
    raw_calls = [item for item in seen if item[0] == "from_raw"]
    assert raw_calls, "expected from_raw() to be called"
    assert all("cell_name" not in kwargs for _name, kwargs in raw_calls)

    saved = tmp_path / "stem.cellpy"
    stem = cellpy.get(CUSTOM_CSV, **RAW_KWARGS)
    stem.save(saved)
    seen.clear()
    cellpy.get(saved, cell_name="SAL_010", testing=True)

    load_calls = [item for item in seen if item[0] == "load"]
    assert load_calls, "expected load() to be called"
    assert all("cell_name" not in kwargs for _name, kwargs in load_calls)


def test_missing_raw_file_still_reports_no_data():
    with pytest.raises(NoDataFound):
        cellpy.get(
            "missing.csv",
            instrument="pec_csv",
            cell_name="SAL_010",
            testing=True,
        )


def test_build_cellpy_file_stores_cell_name(tmp_path):
    path = tmp_path / "built.cellpy"
    build_cellpy_file(
        [CUSTOM_CSV],
        path,
        cell_name="SAL_010",
        instrument_file=str(CUSTOM_YML),
        testing=True,
    )
    opened = cellpy.get(path, testing=True)
    assert opened.cell_name == "SAL_010"
    assert opened.data.cell_name == "SAL_010"


def test_cell_name_of_several_files_follows_the_file_order():
    """The name was joined from a set, so it changed from run to run."""
    cell = CellpyCell.vacant()
    files = [f"20210210_FC_0{i}.res" for i in (3, 1, 4, 2, 1)]

    cell_metadata.invent_a_cell_name(cell, files, override=True)

    assert cell.cell_name == "20210210_FC_03-20210210_FC_01-20210210_FC_04-20210210_FC_02"


@pytest.mark.parametrize("suffix", [".cellpy", ".h5"])
@pytest.mark.parametrize("reopened", [False, True])
def test_name_set_on_a_loaded_cell_is_saved(tmp_path, suffix, reopened):
    cell = cellpy.get(CUSTOM_CSV, **RAW_KWARGS)
    if reopened:
        first = tmp_path / "first.cellpy"
        cell.save(first)
        cell = cellpy.get(first, testing=True)

    cell.cell_name = "SAL_010"
    assert cell.data.cell_name == "SAL_010"

    path = tmp_path / f"second{suffix}"
    cell.save(path)
    assert cellpy.get(path, testing=True).cell_name == "SAL_010"


def test_naming_the_parts_of_a_split_cell_keeps_the_names_apart():
    """The parts shared one metadata object with the cell they came from."""
    cell = cellpy.get(CUSTOM_CSV, **RAW_KWARGS)
    first, second = CellpyCell.vacant(cell), CellpyCell.vacant(cell)

    first.cell_name = "first"
    second.cell_name = "second"

    names = [c.data.cell_name for c in (cell, first, second)]
    assert names == ["custom_data_001", "first", "second"]


def test_name_from_the_loader_is_kept_when_there_is_no_filename():
    cell = CellpyCell(initialize=True)
    cell.data.cell_name = "from_loader"
    cell_metadata.invent_a_cell_name(cell, None)
    assert cell.data.cell_name == "from_loader"

    unnamed = CellpyCell(initialize=True)
    cell_metadata.invent_a_cell_name(unnamed, None)
    assert unnamed.cell_name == "nameless"
