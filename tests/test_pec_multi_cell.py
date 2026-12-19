"""PEC csv exports holding several cells side by side (#827).

``testdata/data/pec_multi_cell.csv`` is the sample file from issue #827 (not
real battery data), trimmed to its data rows: five cells of one test, each with
its own copy of the column headers; cell 3 has no ``Station Temperature``
column. The original pads every cell with ~58 000 empty rows; the fixture keeps
three of them.

The parity tests build a two-cell export from ``pec.csv`` (real data) with
cells of different lengths, so each cell can be compared with the same rows
read as a single-cell export.
"""

from pathlib import Path

import pandas as pd
import pytest

import cellpy
from cellpy.exceptions import LoaderError
from cellpy.readers.instruments.pec_csv import (
    LOADER,
    PecCsvReader,
    list_pec_csv_cells,
    load_pec_csv_cells,
)

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data"
MULTI = DATA / "pec_multi_cell.csv"
PEC_CSV = DATA / "pec.csv"
SAMPLE_CELLS = [f"TestCell-0{i}" for i in range(1, 6)]
GET_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)


def _split_pec(path):
    """``(preamble lines, header fields, data rows as field lists)`` of a single-cell export."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("Test,Cell,"))
    return lines[:start], lines[start].split(","), [line.split(",") for line in lines[start + 1 :]]


def _write(path, preamble, header, rows):
    path.write_text("\n".join(preamble + [",".join(header)] + [",".join(r) for r in rows]) + "\n", encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def two_cells(tmp_path_factory):
    """A two-cell export from ``pec.csv`` and the two single-cell exports it holds.

    Cell A is rows 0-2999, cell B rows 3000-4999 (shorter: padded with empty
    fields, as PEC does).
    """
    folder = tmp_path_factory.mktemp("pec827")
    preamble, header, rows = _split_pec(PEC_CSV)
    width = len(header)
    cell_a, cell_b = rows[:3000], rows[3000:5000]
    padding = [""] * width
    combined = [a + (cell_b[i] if i < len(cell_b) else padding) for i, a in enumerate(cell_a)]
    return (
        _write(folder / "two_cells.csv", preamble, header + header, combined),
        _write(folder / "cell_a.csv", preamble, header, cell_a),
        _write(folder / "cell_b.csv", preamble, header, cell_b),
    )


def test_single_cell_export_has_no_blocks():
    reader = PecCsvReader()
    reader.open(PEC_CSV)
    assert reader.cell_blocks is None
    assert len(list_pec_csv_cells(PEC_CSV)) == 1


def test_sample_blocks_and_names():
    reader = PecCsvReader()
    reader.open(MULTI)
    assert [stop - start for start, stop in reader.cell_blocks] == [39, 39, 38, 39, 39]
    assert list_pec_csv_cells(MULTI) == SAMPLE_CELLS


def test_loader_gives_one_result_per_cell():
    results = LOADER().load(MULTI)
    assert [r.test_meta.cell_name for r in results] == SAMPLE_CELLS
    # the empty padding rows below the data are dropped
    assert [r.raw.height for r in results] == [51] * 5
    assert results[0].raw["potential"][0] == pytest.approx(3.7)


@pytest.mark.parametrize("cell", ["TestCell-04", 3])
def test_loader_picks_one_cell(cell):
    (result,) = LOADER().load(MULTI, cell=cell)
    assert result.test_meta.cell_name == "TestCell-04"


@pytest.mark.parametrize("cell", ["TestCell-09", 5, -1])
def test_unknown_cell_raises(cell):
    with pytest.raises(LoaderError, match="TestCell-01"):
        LOADER().load(MULTI, cell=cell)


def test_get_needs_a_cell():
    with pytest.raises(ValueError, match="holds 5 cells"):
        cellpy.get(MULTI, **GET_KWARGS)


def test_get_one_cell_of_sample():
    c = cellpy.get(MULTI, cell="TestCell-03", **GET_KWARGS)
    assert c.cell_name == "TestCell-03"
    assert len(c.data.raw) == 51
    meta = c.data.custom_info["pec_metadata"]
    assert meta["cell_id"] == "TestCell-03"
    assert meta["cell"] == 2
    assert meta["cells_in_file"] == SAMPLE_CELLS
    # cell 3 has no Station Temperature column, the others have it
    assert "station_temperature_degc" not in c.data.raw.columns
    assert "station_temperature_degc" in cellpy.get(MULTI, cell=0, **GET_KWARGS).data.raw.columns


def test_load_pec_csv_cells():
    cells = load_pec_csv_cells(MULTI, mass=1.0, testing=True)
    assert list(cells) == SAMPLE_CELLS
    assert [c.cell_name for c in cells.values()] == SAMPLE_CELLS
    with pytest.raises(TypeError):
        load_pec_csv_cells(MULTI, cell=1)


def test_chunked_read_refuses_multi_cell():
    with pytest.raises(LoaderError, match="chunked"):
        cellpy.get(MULTI, chunk_rows=10, **GET_KWARGS)


def test_single_cell_export_takes_cell_zero():
    whole = cellpy.get(PEC_CSV, **GET_KWARGS)
    picked = cellpy.get(PEC_CSV, cell=0, **GET_KWARGS)
    pd.testing.assert_frame_equal(picked.data.raw, whole.data.raw)
    with pytest.raises(LoaderError):
        cellpy.get(PEC_CSV, cell=1, **GET_KWARGS)


@pytest.mark.parametrize("position", [0, 1])
def test_cell_matches_single_cell_export(two_cells, position):
    combined, *singles = two_cells
    picked = cellpy.get(combined, cell=position, **GET_KWARGS)
    alone = cellpy.get(singles[position], **GET_KWARGS)
    for name in ("raw", "steps", "summary"):
        pd.testing.assert_frame_equal(getattr(picked.data, name), getattr(alone.data, name), obj=name)


def test_update_keeps_the_cell(two_cells):
    combined, _, cell_b = two_cells
    c = cellpy.get(combined, cell=1, **GET_KWARGS)
    assert c.update(force=True)
    pd.testing.assert_frame_equal(c.data.raw, cellpy.get(cell_b, **GET_KWARGS).data.raw)
