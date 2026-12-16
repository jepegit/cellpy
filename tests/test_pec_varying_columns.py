"""Multi-file PEC builds whose exports have different columns (#1319).

A PEC export has a column for each variable of its test program
(``<name> [VarN] (<unit>)``), and the program can change between exports of
one cell. A cell built from such files has the union of their columns, with
nulls where a file has no value, as a multi-file ``cellpy.get`` already gives.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import cellpy
import cellpy.config as config
from cellpy.readers.streaming import append_to_cellpy_file, build_cellpy_file

pytestmark = pytest.mark.essential

DATA = Path(__file__).resolve().parents[1] / "testdata" / "data" / "pec_multiple_tests"
PEC_FILES = [DATA / name for name in ("Test25195.csv", "Test25205.csv", "Test25209.csv")]
PEC_KWARGS = dict(instrument="pec_csv", mass=1.0, testing=True)
EXTRA = "Loop_counter [Var7] (mV)"
EXTRA_NATIVE = "loop_counter_[var7]_mv"


@pytest.fixture(autouse=True, params=["polars", "pandas"])
def chunk_engine(request, monkeypatch):
    monkeypatch.setattr(config.reader, "chunk_engine", request.param, raising=False)
    return request.param


def _with_extra_column(src: Path, dst: Path) -> Path:
    """``src`` with an extra variable column holding the data row number."""
    lines = src.read_text(encoding="utf-8-sig").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("Test,Cell,"))
    table = [lines[start] + f",{EXTRA}"]
    table += [f"{line},{i}" for i, line in enumerate(lines[start + 1 :]) if line]
    dst.write_text("\n".join(lines[:start] + table) + "\n", encoding="utf-8")
    return dst


@pytest.fixture
def files(tmp_path):
    """Three exports; only the middle one has the extra column."""
    return [PEC_FILES[0], _with_extra_column(PEC_FILES[1], tmp_path / PEC_FILES[1].name), PEC_FILES[2]]


def _check_extra_column(cell, files):
    raw = cell.data.raw
    assert raw.columns[-1] == EXTRA_NATIVE
    rows = [len(pd.read_csv(f, skiprows=_header_row(f))) for f in files]
    values = raw[EXTRA_NATIVE]
    assert values.iloc[: rows[0]].isna().all()
    assert values.iloc[rows[0] : rows[0] + rows[1]].tolist() == list(range(rows[1]))
    assert values.iloc[rows[0] + rows[1] :].isna().all()


def _header_row(path: Path) -> int:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return next(i for i, line in enumerate(lines) if line.startswith("Test,Cell,"))


@pytest.mark.parametrize("chunk_rows", [None, 6])
def test_build_takes_the_union_of_the_columns(tmp_path, files, chunk_rows):
    path = build_cellpy_file(files, tmp_path / "cell.cellpy", chunk_rows=chunk_rows, **PEC_KWARGS)
    cell = cellpy.get(path, testing=True)
    _check_extra_column(cell, files)
    in_memory = cellpy.get(files, **PEC_KWARGS)
    pd.testing.assert_series_equal(in_memory.data.raw[EXTRA_NATIVE], cell.data.raw[EXTRA_NATIVE], check_dtype=False)
    for name in ("steps", "summary"):
        pd.testing.assert_frame_equal(getattr(cell.data, name), getattr(in_memory.data, name), obj=name)


@pytest.mark.parametrize("chunk_rows", [None, 6])
def test_append_takes_the_union_of_the_columns(tmp_path, files, chunk_rows):
    whole = build_cellpy_file(files, tmp_path / "whole.cellpy", **PEC_KWARGS)
    base = build_cellpy_file(files[:1], tmp_path / "cell.cellpy", **PEC_KWARGS)
    assert append_to_cellpy_file(base, files, chunk_rows=chunk_rows) == [f.name for f in files[1:]]
    appended, expected = cellpy.get(base, testing=True), cellpy.get(whole, testing=True)
    for name in ("raw", "steps", "summary"):
        pd.testing.assert_frame_equal(getattr(appended.data, name), getattr(expected.data, name), obj=name)


def test_append_raw_takes_the_union_of_the_columns(files):
    cell = cellpy.get(files[:1], **PEC_KWARGS)
    assert cell.append_raw(files) == [f.name for f in files[1:]]
    _check_extra_column(cell, files)
